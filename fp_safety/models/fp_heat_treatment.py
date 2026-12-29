# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

APPROVER_GROUPS = ('fp_safety.group_fp_food_safety', 'fp_base.group_fp_manager')
HEAT_LOCKED_STATES = ('completed', 'under_review', 'approved', 'failed')
# Records whose evaluation still depends on the live process criteria.
HEAT_OPEN_STATES = ('in_progress', 'completed', 'under_review')
# Process fields that define the validated scheduled process (critical limits).
HEAT_CRITERIA_FIELDS = (
    'min_temp', 'min_temp_display', 'has_max_temp', 'max_temp', 'max_temp_display',
    'min_holding_minutes', 'has_max_holding', 'max_holding_minutes',
    'monitoring_frequency_minutes', 'min_readings_required', 'product_tmpl_ids',
)
HEAT_FUTURE_TOLERANCE = timedelta(minutes=5)


class FpHeatTreatmentProcess(models.Model):
    """Configuration of a thermal process (pasteurization, cooking, sterilization, etc.)
    with product-specific time-temperature acceptance criteria."""

    _name = 'fp.heat.treatment.process'
    _inherit = ['mail.thread', 'fp.audit.mixin']
    _description = 'Heat-Treatment Process'
    _order = 'name, id'
    _check_company_auto = True
    _fp_audit_fields = (
        'name', 'code', 'treatment_type', 'plant_id', 'line_id', 'line', 'min_temp',
        'has_max_temp', 'max_temp', 'min_holding_minutes', 'has_max_holding',
        'max_holding_minutes', 'min_readings_required', 'active',
    )

    name = fields.Char(
        string='Process name', required=True, tracking=True,
        help="Descriptive name of the validated thermal process (e.g. HTST Milk Pasteurization).")
    code = fields.Char(
        string='Reference / Code', required=True, tracking=True,
        help="Unique process code per company.")
    active = fields.Boolean(default=True, help="Uncheck to archive this process; archived processes cannot be started.")
    treatment_type = fields.Selection(
        [('pasteurization', 'Pasteurization'), ('cooking', 'Cooking'),
         ('sterilization', 'Sterilization / Retort'), ('blanching', 'Blanching'),
         ('baking', 'Baking'), ('other', 'Other')],
        string='Heat-treatment type', required=True, default='pasteurization', tracking=True,
        help="Category of thermal lethality or heat-processing step.")
    plant_id = fields.Many2one(
        'stock.warehouse', string='Plant', index='btree_not_null', check_company=True,
        help="Plant where this heat-treatment process is executed.")
    line_id = fields.Many2one(
        'mrp.workcenter', string='Production line', check_company=True,
        domain="[('plant_id', '=', plant_id)] if plant_id else []",
        help="Production line where this process runs.")
    line = fields.Char(
        string='Production line (name)', compute='_compute_line', store=True, readonly=False,
        help="Production line or work area for this process.")
    product_tmpl_ids = fields.Many2many(
        'product.template', 'fp_heat_process_product_rel', 'process_id', 'product_tmpl_id',
        string='Products', domain="[('fp_is_food', '=', True)]", check_company=True,
        help="Food products validated to run under this process's time-temperature criteria.")
    min_temp = fields.Float(string='Min temperature (°C)', default=72.0, required=True)
    min_temp_display = fields.Float(
        string='Minimum temperature', compute='_compute_temp_display',
        inverse='_inverse_min_temp_display', digits=(16, 2),
        help="Minimum holding-phase temperature required to achieve lethality.")
    has_max_temp = fields.Boolean(
        string='Enforce max temperature',
        help="Enable if exceeding an upper temperature limit must also fail the batch.")
    max_temp = fields.Float(string='Max temperature (°C)')
    max_temp_display = fields.Float(
        string='Maximum temperature', compute='_compute_temp_display',
        inverse='_inverse_max_temp_display', digits=(16, 2),
        help="Maximum permitted holding-phase temperature when enforced.")
    temp_unit_label = fields.Char(compute='_compute_temp_display')
    min_holding_minutes = fields.Float(
        string='Min holding time (min)', default=15.0, required=True, digits=(16, 2),
        help="Minimum required duration (in minutes) between the first and last Holding-phase readings.")
    has_max_holding = fields.Boolean(
        string='Enforce max holding time',
        help="Enable if holding longer than a maximum duration must fail the batch.")
    max_holding_minutes = fields.Float(
        string='Max holding time (min)', digits=(16, 2),
        help="Maximum permitted holding duration (in minutes) when enforced.")
    monitoring_frequency_minutes = fields.Float(
        string='Monitoring interval (min)', default=15.0, required=True,
        help="Maximum interval allowed between two temperature readings during the holding phase. "
             "A longer gap is a monitoring failure of the CCP.")
    min_readings_required = fields.Integer(
        string='Minimum holding readings', default=2, required=True,
        help="Minimum number of timestamped readings in the holding phase required to validate the cycle.")
    equipment_id = fields.Many2one(
        'maintenance.equipment', string='Processing equipment', check_company=True,
        help="Default pasteurizer, oven, retort, or thermal vessel used for this process.")
    measurement_device_id = fields.Many2one(
        'maintenance.equipment', string='Default temperature device', check_company=True,
        help="Default calibrated thermometer, probe, or RTD used to monitor this process.")
    operator_ids = fields.Many2many(
        'res.users', 'fp_heat_process_operator_rel', 'process_id', 'user_id',
        string='Responsible operators',
        help="If set, only these authorized operators can start runs for this process.")
    supervisor_id = fields.Many2one(
        'res.users', string='Responsible supervisor',
        help="Supervisor authorized to verify completed runs and assigned failure CAPAs.")
    haccp_plan_id = fields.Many2one(
        'fp.haccp.plan', string='HACCP plan', check_company=True,
        help="Applicable HACCP plan governing this thermal CCP.")
    plan_ccp_id = fields.Many2one(
        'fp.haccp.plan.ccp', string='Plan CCP',
        domain="[('plan_id', '=', haccp_plan_id)]",
        help="Specific Critical Control Point line from the selected HACCP plan.")
    company_id = fields.Many2one(
        'res.company', required=True, index=True, default=lambda self: self.env.company)
    record_count = fields.Integer(compute='_compute_record_count')

    _code_company_uniq = models.Constraint(
        'unique(code, company_id)', "The process reference/code must be unique per company.")

    @api.depends('line_id.name')
    def _compute_line(self):
        for proc in self:
            if proc.line_id:
                proc.line = proc.line_id.name

    @api.depends('min_temp', 'max_temp')
    @api.depends_context('company')
    def _compute_temp_display(self):
        unit = self.env['fp.unit']
        for proc in self:
            proc.min_temp_display = unit.temperature_to_display(proc.min_temp, proc.company_id)
            proc.max_temp_display = unit.temperature_to_display(proc.max_temp, proc.company_id)
            proc.temp_unit_label = unit.unit_label('temperature', proc.company_id)

    def _inverse_min_temp_display(self):
        unit = self.env['fp.unit']
        for proc in self:
            proc.min_temp = unit.temperature_from_display(proc.min_temp_display, proc.company_id)

    def _inverse_max_temp_display(self):
        unit = self.env['fp.unit']
        for proc in self:
            proc.max_temp = unit.temperature_from_display(proc.max_temp_display, proc.company_id)

    @api.constrains('min_temp', 'has_max_temp', 'max_temp',
                    'min_holding_minutes', 'has_max_holding', 'max_holding_minutes',
                    'min_readings_required', 'monitoring_frequency_minutes')
    def _check_criteria(self):
        for proc in self:
            if proc.has_max_temp and proc.max_temp < proc.min_temp:
                raise ValidationError(self.env._("Maximum temperature cannot be below minimum temperature."))
            if proc.min_holding_minutes <= 0:
                raise ValidationError(self.env._("Minimum holding time must be greater than zero."))
            if proc.has_max_holding and proc.max_holding_minutes < proc.min_holding_minutes:
                raise ValidationError(self.env._("Maximum holding time cannot be below minimum holding time."))
            if proc.min_readings_required < 2:
                raise ValidationError(self.env._(
                    "At least two holding-phase readings must be required to prove the holding time."))
            if proc.monitoring_frequency_minutes <= 0:
                raise ValidationError(self.env._("The monitoring interval must be greater than zero."))

    @api.constrains('haccp_plan_id', 'plan_ccp_id')
    def _check_plan_ccp(self):
        for proc in self:
            if proc.plan_ccp_id and proc.plan_ccp_id.plan_id != proc.haccp_plan_id:
                raise ValidationError(self.env._("The plan CCP must belong to the selected HACCP plan."))

    def write(self, vals):
        # Critical limits of a scheduled process cannot change under a run that is still being
        # evaluated: completion and QA approval re-check the profile against these limits.
        if set(vals) & set(HEAT_CRITERIA_FIELDS):
            open_records = self.env['fp.heat.treatment.record'].sudo().search([
                ('process_id', 'in', self.ids), ('state', 'in', HEAT_OPEN_STATES)], limit=1)
            if open_records:
                raise UserError(self.env._(
                    "Process %(proc)s has run %(rec)s in progress or awaiting approval. Finish it before "
                    "changing the acceptance criteria.",
                    proc=open_records.process_id.display_name, rec=open_records.name))
        return super().write(vals)

    def _compute_record_count(self):
        counts = dict(self.env['fp.heat.treatment.record']._read_group(
            [('process_id', 'in', self.ids)], ['process_id'], ['__count']))
        for proc in self:
            proc.record_count = counts.get(proc, 0)

    def action_view_records(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._("Heat-Treatment Records"),
            'res_model': 'fp.heat.treatment.record',
            'view_mode': 'list,form',
            'domain': [('process_id', '=', self.id)],
            'context': {'default_process_id': self.id},
        }


class FpHeatTreatmentRecord(models.Model):
    """Traceable heat-treatment batch record with multi-reading time-temperature profile,
    automatic full-profile validation, multi-stage approval, and failure escalation."""

    _name = 'fp.heat.treatment.record'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'fp.audit.mixin']
    _description = 'Heat-Treatment Record'
    _order = 'start_time desc, id desc'
    _check_company_auto = True
    _fp_audit_state_field = 'state'
    _fp_audit_fields = (
        'process_id', 'product_tmpl_id', 'lot_id', 'production_ref',
        'equipment_id', 'measurement_device_id', 'start_time', 'end_time',
        'holding_minutes', 'validation_result',
    )

    name = fields.Char(copy=False, readonly=True, default='New', help="Unique heat-treatment record number.")
    process_id = fields.Many2one(
        'fp.heat.treatment.process', string='Heat-treatment process', required=True,
        index=True, ondelete='restrict', check_company=True, tracking=True,
        help="Validated thermal process defining the time, temperature, and monitoring criteria.")
    treatment_type = fields.Selection(
        related='process_id.treatment_type', store=True,
        help="Type of thermal treatment from the selected process.")
    plant_id = fields.Many2one(
        'stock.warehouse', string='Plant', index='btree_not_null', check_company=True,
        help="Plant where the thermal process is performed.")
    line_id = fields.Many2one(
        'mrp.workcenter', string='Production line', check_company=True,
        domain="[('plant_id', '=', plant_id)] if plant_id else []",
        help="Production line where the batch is processed.")
    line = fields.Char(
        string='Production line (name)', compute='_compute_line', store=True, readonly=False,
        help="Production line where the batch is processed.")
    product_tmpl_id = fields.Many2one(
        'product.template', string='Product', required=True,
        domain="[('fp_is_food', '=', True)]", index='btree_not_null', check_company=True,
        help="Food product being heat-treated (must be validated on the selected process).")
    lot_id = fields.Many2one(
        'stock.lot', string='Batch / Lot', index='btree_not_null', check_company=True,
        domain="[('product_id.product_tmpl_id', '=', product_tmpl_id)] if product_tmpl_id else []",
        help="Production batch or lot undergoing heat treatment; automatically placed on hold on failure.")
    production_ref = fields.Char(string='Production order', help="Optional production order reference.")
    equipment_id = fields.Many2one(
        'maintenance.equipment', string='Processing equipment', check_company=True, index='btree_not_null',
        help="Pasteurizer, cooker, or retort used for this run.")
    measurement_device_id = fields.Many2one(
        'maintenance.equipment', string='Temperature device', check_company=True,
        help="Thermometer, probe, or RTD used for monitoring. Must be in calibration.")
    haccp_plan_id = fields.Many2one(
        related='process_id.haccp_plan_id', store=True,
        help="HACCP plan linked to the selected heat-treatment process.")
    plan_ccp_id = fields.Many2one(
        related='process_id.plan_ccp_id', store=True,
        help="Critical Control Point linked to the selected heat-treatment process.")
    process_min_temp_display = fields.Float(
        related='process_id.min_temp_display', string='Target min temp')
    process_has_max_temp = fields.Boolean(related='process_id.has_max_temp')
    process_max_temp_display = fields.Float(
        related='process_id.max_temp_display', string='Target max temp')
    process_min_holding_minutes = fields.Float(
        related='process_id.min_holding_minutes', string='Required holding (min)')
    process_has_max_holding = fields.Boolean(related='process_id.has_max_holding')
    process_max_holding_minutes = fields.Float(
        related='process_id.max_holding_minutes', string='Max holding (min)')
    process_monitoring_frequency_minutes = fields.Float(
        related='process_id.monitoring_frequency_minutes', string='Max interval (min)')
    process_min_readings_required = fields.Integer(
        related='process_id.min_readings_required', string='Min holding readings')
    live_validation_ready = fields.Boolean(compute='_compute_live_validation')
    live_validation_message = fields.Text(compute='_compute_live_validation')
    start_time = fields.Datetime(
        string='Start time', default=fields.Datetime.now, index=True, copy=False,
        help="Date and time when the thermal cycle started.")
    end_time = fields.Datetime(
        string='End time', copy=False,
        help="Date and time when the thermal cycle ended (auto-filled on completion if left blank).")
    holding_minutes = fields.Float(
        string='Holding duration (min)', compute='_compute_holding_minutes', store=True, digits=(16, 2),
        help="Time proven by the readings of the holding phase: from the first to the last holding reading. "
             "It cannot be typed in.")
    cycle_minutes = fields.Float(
        string='Cycle duration (min)', compute='_compute_cycle_minutes', store=True, digits=(16, 2),
        help="Total elapsed time in minutes between Start time and End time.")
    state = fields.Selection(
        [('draft', 'Draft'), ('in_progress', 'In Progress'), ('completed', 'Completed'),
         ('under_review', 'Under Review'), ('approved', 'Approved'), ('failed', 'Failed')],
        default='draft', required=True, readonly=True, copy=False, tracking=True, index=True,
        help="Workflow stage: Draft -> In Progress -> Completed -> Under Review -> Approved (or Failed).")
    validation_result = fields.Selection(
        [('pending', 'Pending'), ('pass', 'Pass'), ('fail', 'Fail')],
        default='pending', readonly=True, copy=False, tracking=True, index=True,
        help="Automatic evaluation result of the complete time-temperature profile.")
    validation_summary = fields.Text(
        readonly=True, copy=False,
        help="Detailed summary of profile validation pass or failure reasons.")
    reading_ids = fields.One2many(
        'fp.heat.treatment.reading', 'record_id', string='Temperature readings', copy=False,
        help="Timestamped temperature readings recorded during the cycle.")
    reading_count = fields.Integer(compute='_compute_reading_stats', help="Total number of recorded readings.")
    min_recorded_temp_display = fields.Float(
        string='Min recorded temp', compute='_compute_reading_stats', digits=(16, 2),
        help="Lowest temperature recorded across all readings in this cycle.")
    max_recorded_temp_display = fields.Float(
        string='Max recorded temp', compute='_compute_reading_stats', digits=(16, 2),
        help="Highest temperature recorded across all readings in this cycle.")
    temp_unit_label = fields.Char(compute='_compute_reading_stats')
    operator_id = fields.Many2one(
        'res.users', string='Operator', required=True, default=lambda self: self.env.user, tracking=True,
        help="Operator responsible for running and monitoring this heat-treatment cycle.")
    operator_confirmed_by = fields.Many2one(
        'res.users', readonly=True, copy=False,
        help="User who completed and submitted the run.")
    operator_confirmed_date = fields.Datetime(
        readonly=True, copy=False,
        help="Timestamp when the operator completed the run.")
    supervisor_id = fields.Many2one(
        'res.users', string='Verified by (Supervisor)', readonly=True, copy=False,
        help="Independent supervisor who verified the completed run.")
    supervisor_verified_date = fields.Datetime(
        readonly=True, copy=False,
        help="Timestamp of supervisor verification.")
    qa_approved_by = fields.Many2one(
        'res.users', string='Approved by (QA)', readonly=True, copy=False,
        help="Food Safety Admin or Manager who gave final QA approval.")
    qa_approved_date = fields.Datetime(
        readonly=True, copy=False,
        help="Timestamp of final QA approval.")
    rejection_reason = fields.Text(
        string='Rejection reason', tracking=True, copy=False,
        help="Mandatory reason entered when rejecting a completed or under-review run.")
    reprocess_of_id = fields.Many2one(
        'fp.heat.treatment.record', string='Reprocess / Retest of',
        check_company=True, copy=False,
        help="Link to the failed heat-treatment run being reprocessed or retested.")
    reprocess_ids = fields.One2many(
        'fp.heat.treatment.record', 'reprocess_of_id', string='Reprocess / Retest runs')
    has_reprocess = fields.Boolean(
        string='Already retested', compute='_compute_has_reprocess', store=True, index=True,
        help="True once a reprocess/retest run has been created for this failed record.")
    hold_id = fields.Many2one(
        'fp.hold', string='Hold', readonly=True, copy=False, ondelete='set null',
        help="Lethality-deviation batch hold automatically created when this run failed.")
    ncr_id = fields.Many2one(
        'fp.ncr', string='NCR', readonly=True, copy=False, ondelete='set null',
        help="Critical Non-Conformance Report automatically opened on failure.")
    capa_id = fields.Many2one(
        'fp.capa', string='CAPA', readonly=True, copy=False, ondelete='set null',
        help="Corrective and Preventive Action linked to the failure NCR.")
    remarks = fields.Text(copy=False, help="Operator or QA remarks for this heat-treatment run.")
    evidence_attachment_ids = fields.Many2many(
        'ir.attachment', 'fp_heat_record_attachment_rel', 'record_id', 'attachment_id',
        string='Supporting evidence', copy=False,
        help="Thermograph charts, probe logs, or supporting documents.")
    company_id = fields.Many2one(
        'res.company', required=True, index=True, default=lambda self: self.env.company)

    @api.depends('line_id.name')
    def _compute_line(self):
        for rec in self:
            if rec.line_id:
                rec.line = rec.line_id.name

    @api.depends('reading_ids.reading_time', 'reading_ids.stage_phase')
    def _compute_holding_minutes(self):
        for rec in self:
            times = sorted(rec._holding_readings().mapped('reading_time'))
            rec.holding_minutes = (times[-1] - times[0]).total_seconds() / 60.0 if len(times) > 1 else 0.0

    @api.depends('start_time', 'end_time')
    def _compute_cycle_minutes(self):
        for rec in self:
            if rec.start_time and rec.end_time and rec.end_time > rec.start_time:
                rec.cycle_minutes = (rec.end_time - rec.start_time).total_seconds() / 60.0
            else:
                rec.cycle_minutes = 0.0

    def _holding_readings(self):
        self.ensure_one()
        return self.reading_ids.filtered(lambda r: r.stage_phase == 'holding').sorted(
            lambda r: (r.reading_time, r.id))

    @api.constrains('start_time', 'end_time')
    def _check_times(self):
        limit = fields.Datetime.now() + HEAT_FUTURE_TOLERANCE
        for rec in self:
            if rec.start_time and rec.end_time and rec.end_time <= rec.start_time:
                raise ValidationError(self.env._("The end time must be after the start time."))
            if (rec.start_time and rec.start_time > limit) or (rec.end_time and rec.end_time > limit):
                raise ValidationError(self.env._("A heat-treatment record cannot be dated in the future."))

    @api.constrains('process_id', 'product_tmpl_id', 'lot_id')
    def _check_product(self):
        for rec in self:
            approved = rec.process_id.product_tmpl_ids
            if approved and rec.product_tmpl_id and rec.product_tmpl_id not in approved:
                raise ValidationError(self.env._(
                    "%(product)s is not validated for heat-treatment process %(proc)s.",
                    product=rec.product_tmpl_id.display_name, proc=rec.process_id.display_name))
            if rec.lot_id and rec.product_tmpl_id and rec.lot_id.product_id.product_tmpl_id != rec.product_tmpl_id:
                raise ValidationError(self.env._(
                    "Lot %(lot)s is not a lot of %(product)s.",
                    lot=rec.lot_id.display_name, product=rec.product_tmpl_id.display_name))

    @api.depends('reprocess_ids')
    def _compute_has_reprocess(self):
        for rec in self:
            rec.has_reprocess = bool(rec.reprocess_ids)

    @api.constrains('reprocess_of_id', 'product_tmpl_id')
    def _check_reprocess_of(self):
        for rec in self:
            origin = rec.reprocess_of_id
            if not origin:
                continue
            if origin == rec:
                raise ValidationError(self.env._("A record cannot be a reprocess of itself."))
            if origin.state != 'failed':
                raise ValidationError(self.env._(
                    "Only a failed heat-treatment record can be reprocessed (%s is not failed).", origin.name))
            other_reprocess = origin.reprocess_ids.filtered(lambda r: r != rec)
            if other_reprocess:
                raise ValidationError(self.env._(
                    "%(origin)s already has a reprocess/retest run (%(child)s).",
                    origin=origin.name, child=other_reprocess[0].name))
            if origin.product_tmpl_id != rec.product_tmpl_id:
                raise ValidationError(self.env._("A reprocess must be for the same product as the failed run."))

    @api.depends('reading_ids.temperature')
    @api.depends_context('company')
    def _compute_reading_stats(self):
        unit = self.env['fp.unit']
        for rec in self:
            rec.reading_count = len(rec.reading_ids)
            rec.temp_unit_label = unit.unit_label('temperature', rec.company_id)
            temps = rec.reading_ids.mapped('temperature')
            if temps:
                rec.min_recorded_temp_display = unit.temperature_to_display(min(temps), rec.company_id)
                rec.max_recorded_temp_display = unit.temperature_to_display(max(temps), rec.company_id)
            else:
                rec.min_recorded_temp_display = 0.0
                rec.max_recorded_temp_display = 0.0

    @api.onchange('process_id')
    def _onchange_process_id(self):
        proc = self.process_id
        if not proc:
            return
        self.plant_id = proc.plant_id
        self.line_id = proc.line_id
        self.line = proc.line
        self.equipment_id = proc.equipment_id
        self.measurement_device_id = proc.measurement_device_id
        if len(proc.product_tmpl_ids) == 1:
            self.product_tmpl_id = proc.product_tmpl_ids

    @api.onchange('product_tmpl_id')
    def _onchange_product_tmpl_id(self):
        if self.lot_id and self.product_tmpl_id and self.lot_id.product_id.product_tmpl_id != self.product_tmpl_id:
            self.lot_id = False

    @api.onchange('reprocess_of_id')
    def _onchange_reprocess_of_id(self):
        origin = self.reprocess_of_id
        if not origin:
            return
        self.process_id = origin.process_id
        self.plant_id = origin.plant_id
        self.line_id = origin.line_id
        self.line = origin.line
        self.product_tmpl_id = origin.product_tmpl_id
        self.lot_id = origin.lot_id
        self.equipment_id = origin.equipment_id
        self.measurement_device_id = origin.measurement_device_id
        self.production_ref = origin.production_ref

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', 'New') in ('New', False):
                vals['name'] = self.env['ir.sequence'].next_by_code('fp.heat.treatment.record') or 'New'
            if vals.get('process_id'):
                proc = self.env['fp.heat.treatment.process'].browse(vals['process_id'])
                vals.setdefault('plant_id', proc.plant_id.id)
                vals.setdefault('line_id', proc.line_id.id)
                vals.setdefault('line', proc.line)
                vals.setdefault('equipment_id', proc.equipment_id.id)
                vals.setdefault('measurement_device_id', proc.measurement_device_id.id)
        return super().create(vals_list)

    def write(self, vals):
        if {'holding_minutes', 'cycle_minutes'} & set(vals):
            raise UserError(self.env._(
                "Holding and cycle durations are calculated from the recorded times and cannot be entered."))
        allowed_when_locked = {'remarks', 'evidence_attachment_ids', 'rejection_reason'}
        if not self.env.context.get('fp_heat_internal') and (set(vals) - allowed_when_locked):
            if self.filtered(lambda r: r.state in HEAT_LOCKED_STATES):
                raise UserError(self.env._(
                    "A completed or approved heat-treatment record cannot be modified."))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_started(self):
        if self.filtered(lambda r: r.state != 'draft'):
            raise UserError(self.env._("Only a draft heat-treatment record can be deleted."))

    # ----- gates & validation --------------------------------------------

    def _check_devices_ready(self):
        self.ensure_one()
        if not self.measurement_device_id:
            raise UserError(self.env._(
                "Select the temperature device used to monitor %s before starting.", self.name))
        if not self.measurement_device_id.fp_calibration_required:
            raise UserError(self.env._(
                "%s monitors a critical limit and must be under calibration control (Calibration required).",
                self.measurement_device_id.display_name))
        today = fields.Date.context_today(self)
        for device in (self.measurement_device_id, self.equipment_id):
            if not device:
                continue
            if device.fp_calibration_required:
                cal_state = device._fp_calibration_state_on(today)
                if cal_state in ('never', 'overdue', 'failed'):
                    raise UserError(self.env._(
                        "%(device)s is not in calibration (%(state)s). Calibrate it before starting.",
                        device=device.display_name,
                        state=dict(device._fields['fp_calibration_state'].selection)[cal_state]))
            if self.env.user.has_group('fp_safety.group_fp_safety_hygiene'):
                pending = device._fp_hygiene_pending_requests()
                if pending:
                    raise UserError(self.env._(
                        "%(device)s was maintained (%(request)s) and has no verified hygiene sign-off yet.",
                        device=device.display_name, request=pending[0].display_name))
        if self.plant_id:
            self.env['fp.gate'].enforce('stage_start', self)

    def _evaluate_profile(self):
        """Validate the complete time-temperature profile against process criteria."""
        self.ensure_one()
        proc = self.process_id
        unit = self.env['fp.unit']
        label = unit.unit_label('temperature', self.company_id)
        issues = []

        holding = self._holding_readings()
        if not self.start_time or not self.end_time or self.end_time <= self.start_time:
            issues.append(self.env._("End time must be after start time."))
        else:
            outside = self.reading_ids.filtered(
                lambda r: r.reading_time < self.start_time or r.reading_time > self.end_time)
            if outside:
                issues.append(self.env._(
                    "%(cnt)s reading(s) are outside the cycle start and end times.", cnt=len(outside)))
        if len(holding) < proc.min_readings_required:
            issues.append(self.env._(
                "Recorded %(got)s holding reading(s); at least %(req)s required.",
                got=len(holding), req=proc.min_readings_required))
        times = holding.mapped('reading_time')
        # Evaluated from the readings themselves, never from a stored or typed value.
        holding_minutes = (times[-1] - times[0]).total_seconds() / 60.0 if len(times) > 1 else 0.0
        max_gap = max(((b - a).total_seconds() / 60.0 for a, b in zip(times, times[1:])), default=0.0)
        if max_gap > proc.monitoring_frequency_minutes:
            issues.append(self.env._(
                "Monitoring gap of %(gap).1f min between holding readings exceeds the %(freq).1f min interval.",
                gap=max_gap, freq=proc.monitoring_frequency_minutes))
        below_min = holding.filtered(lambda r: r.temperature < proc.min_temp)
        if below_min:
            min_disp = unit.temperature_to_display(proc.min_temp, self.company_id)
            issues.append(self.env._(
                "%(cnt)s holding reading(s) fell below minimum %(limit).2f %(unit)s.",
                cnt=len(below_min), limit=min_disp, unit=label))
        if proc.has_max_temp:
            above_max = holding.filtered(lambda r: r.temperature > proc.max_temp)
            if above_max:
                max_disp = unit.temperature_to_display(proc.max_temp, self.company_id)
                issues.append(self.env._(
                    "%(cnt)s holding reading(s) exceeded maximum %(limit).2f %(unit)s.",
                    cnt=len(above_max), limit=max_disp, unit=label))
        if holding_minutes < proc.min_holding_minutes:
            issues.append(self.env._(
                "Holding duration %(got).1f min is below required %(req).1f min.",
                got=holding_minutes, req=proc.min_holding_minutes))
        if proc.has_max_holding and holding_minutes > proc.max_holding_minutes:
            issues.append(self.env._(
                "Holding duration %(got).1f min exceeds maximum %(max).1f min.",
                got=holding_minutes, max=proc.max_holding_minutes))

        if issues:
            return False, '\n'.join(issues)
        return True, self.env._("All time, temperature, and reading requirements met.")

    @api.depends(
        'state', 'process_id', 'start_time', 'end_time',
        'reading_ids.reading_time', 'reading_ids.stage_phase', 'reading_ids.temperature',
    )
    @api.depends_context('company')
    def _compute_live_validation(self):
        unit = self.env['fp.unit']
        for rec in self:
            if not rec.process_id or rec.state not in ('draft', 'in_progress'):
                rec.live_validation_ready = False
                rec.live_validation_message = False
                continue
            proc = rec.process_id
            label = unit.unit_label('temperature', rec.company_id)
            issues = []
            holding = rec._holding_readings()
            if rec.start_time and rec.end_time and rec.end_time <= rec.start_time:
                issues.append(self.env._("End time must be after start time."))
            elif rec.start_time:
                outside = rec.reading_ids.filtered(
                    lambda r: r.reading_time and (
                        r.reading_time < rec.start_time
                        or (rec.end_time and r.reading_time > rec.end_time)
                    ))
                if outside:
                    issues.append(self.env._(
                        "%(cnt)s reading(s) are outside the cycle start/end times.", cnt=len(outside)))
            if len(holding) < proc.min_readings_required:
                issues.append(self.env._(
                    "Recorded %(got)s holding reading(s); at least %(req)s required.",
                    got=len(holding), req=proc.min_readings_required))
            times = [t for t in holding.mapped('reading_time') if t]
            holding_minutes = (times[-1] - times[0]).total_seconds() / 60.0 if len(times) > 1 else 0.0
            max_gap = max(((b - a).total_seconds() / 60.0 for a, b in zip(times, times[1:])), default=0.0)
            if max_gap > proc.monitoring_frequency_minutes:
                issues.append(self.env._(
                    "Monitoring gap of %(gap).1f min between holding readings exceeds %(freq).1f min.",
                    gap=max_gap, freq=proc.monitoring_frequency_minutes))
            below_min = holding.filtered(lambda r: r.temperature < proc.min_temp)
            if below_min:
                min_disp = unit.temperature_to_display(proc.min_temp, rec.company_id)
                issues.append(self.env._(
                    "%(cnt)s holding reading(s) below minimum %(limit).2f %(unit)s.",
                    cnt=len(below_min), limit=min_disp, unit=label))
            if proc.has_max_temp:
                above_max = holding.filtered(lambda r: r.temperature > proc.max_temp)
                if above_max:
                    max_disp = unit.temperature_to_display(proc.max_temp, rec.company_id)
                    issues.append(self.env._(
                        "%(cnt)s holding reading(s) above maximum %(limit).2f %(unit)s.",
                        cnt=len(above_max), limit=max_disp, unit=label))
            if holding_minutes < proc.min_holding_minutes:
                issues.append(self.env._(
                    "Holding duration %(got).2f min is below required %(req).2f min "
                    "(edit reading timestamps so first and last Holding readings span at least %(req).2f min).",
                    got=holding_minutes, req=proc.min_holding_minutes))
            if proc.has_max_holding and holding_minutes > proc.max_holding_minutes:
                issues.append(self.env._(
                    "Holding duration %(got).2f min exceeds maximum %(max).2f min.",
                    got=holding_minutes, max=proc.max_holding_minutes))
            rec.live_validation_ready = not issues
            rec.live_validation_message = '\n'.join(issues) if issues else self.env._(
                "Ready to complete: all time, temperature, and reading requirements are met.")

    # ----- lifecycle actions ---------------------------------------------

    def action_start(self):
        for rec in self:
            if rec.state != 'draft':
                raise UserError(self.env._("Only a draft heat-treatment record can be started."))
            if not rec.process_id.active:
                raise UserError(self.env._("Process %s is archived and cannot be run.", rec.process_id.name))
            authorized = rec.process_id.operator_ids
            if authorized and rec.operator_id not in authorized:
                raise UserError(self.env._(
                    "%(user)s is not an authorized operator of process %(proc)s.",
                    user=rec.operator_id.name, proc=rec.process_id.name))
            rec._check_devices_ready()
            vals = {'state': 'in_progress'}
            if not rec.start_time:
                vals['start_time'] = fields.Datetime.now()
            rec.with_context(fp_heat_internal=True).write(vals)
        return True

    def action_complete(self):
        for rec in self:
            if rec.state != 'in_progress':
                raise UserError(self.env._("Only an in-progress heat-treatment record can be completed."))
            if not rec.reading_ids:
                raise UserError(self.env._(
                    "Add at least one temperature reading before completing %s.", rec.name))
            if not rec.end_time:
                rec.with_context(fp_heat_internal=True).write({'end_time': fields.Datetime.now()})
            passed, summary = rec._evaluate_profile()
            vals = {
                'operator_confirmed_by': self.env.user.id,
                'operator_confirmed_date': fields.Datetime.now(),
                'validation_result': 'pass' if passed else 'fail',
                'validation_summary': summary,
                'state': 'completed' if passed else 'failed',
            }
            rec.with_context(fp_heat_internal=True).write(vals)
            if not passed:
                rec._fp_handle_failure(summary)
        return True

    def action_submit_review(self):
        for rec in self:
            if rec.state != 'completed':
                raise UserError(self.env._("Only a completed heat-treatment record can be submitted for review."))
            if self.env.user in (rec.operator_confirmed_by | rec.operator_id):
                raise UserError(self.env._("A second person (supervisor/QA) must verify the completed run."))
            supervisor = rec.process_id.supervisor_id
            if supervisor and self.env.user != supervisor and not rec._fp_is_approver():
                raise UserError(self.env._(
                    "Only %(sup)s, the responsible supervisor of %(proc)s, or QA can verify this run.",
                    sup=supervisor.name, proc=rec.process_id.name))
            rec.with_context(fp_heat_internal=True).write({
                'state': 'under_review',
                'supervisor_id': self.env.user.id,
                'supervisor_verified_date': fields.Datetime.now(),
            })
        return True

    def _fp_is_approver(self):
        return self.env.su or any(self.env.user.has_group(xmlid) for xmlid in APPROVER_GROUPS)

    def action_approve(self):
        if not self._fp_is_approver():
            raise UserError(self.env._("Only a Food Safety Admin or Food Processing Manager can approve."))
        for rec in self:
            if rec.state != 'under_review':
                raise UserError(self.env._("Only a record under review can be approved."))
            if self.env.user in (rec.operator_confirmed_by | rec.operator_id):
                raise UserError(self.env._("The operator of the run cannot approve it."))
            passed, summary = rec._evaluate_profile()
            if not passed:
                raise UserError(self.env._("Cannot approve: profile validation failed:\n%s", summary))
            if rec.ncr_id and rec.ncr_id.state != 'closed':
                raise UserError(self.env._("Close linked NCR %s before approving.", rec.ncr_id.name))
            rec.with_context(fp_heat_internal=True).write({
                'state': 'approved',
                'qa_approved_by': self.env.user.id,
                'qa_approved_date': fields.Datetime.now(),
            })
        return True

    def action_reject(self, reason=None):
        if not self._fp_is_approver():
            raise UserError(self.env._("Only a Food Safety Admin or Food Processing Manager can reject."))
        for rec in self:
            if rec.state not in ('completed', 'under_review'):
                raise UserError(self.env._("Only a completed or under-review record can be rejected."))
            note = (reason or rec.rejection_reason or '').strip()
            if not note:
                raise UserError(self.env._("Enter a rejection reason before rejecting."))
            rec.with_context(fp_heat_internal=True).write({
                'state': 'failed',
                'validation_result': 'fail',
                'rejection_reason': note,
                'validation_summary': note,
            })
            rec._fp_handle_failure(note)
        return True

    def _fp_handle_failure(self, summary):
        """Place lethality_deviation hold, open critical NCR + CAPA, and send alert."""
        self.ensure_one()
        if self.hold_id or self.ncr_id:
            return
        note = self.env._(
            "Heat-treatment %(rec)s (%(proc)s) failed for %(prod)s: %(summary)s",
            rec=self.name, proc=self.process_id.name,
            prod=self.product_tmpl_id.display_name, summary=summary)
        hold = self.env['fp.hold'].sudo().create_hold(
            lot=self.lot_id.sudo() or None,
            reason_code='lethality_deviation',
            source_module='fp_safety',
            note=note,
            plant=self.plant_id or None,
            target=None if self.lot_id else self,
        )
        capa = self.env['fp.capa']
        if hold.ncr_id:
            hold.ncr_id.sudo().write({
                'source_model': self._name,
                'source_res_id': self.id,
                'severity': 'critical',
            })
            action_text = self.env._(
                "Quarantine affected batch, investigate thermal deviation on %(eq)s, "
                "and perform authorized disposition or re-processing.",
                eq=self.equipment_id.display_name if self.equipment_id else self.process_id.name)
            capa = hold.ncr_id._fp_open_capa(action_text, self.process_id.supervisor_id)
        self.sudo().with_context(fp_heat_internal=True).write({
            'hold_id': hold.id,
            'ncr_id': hold.ncr_id.id,
            'capa_id': capa.id,
        })
        self.message_post(body=note)
        self.env['fp.alert'].notify(
            'heat_treatment_failed', self, plant=self.plant_id or None, body=note)

    def _open_linked_record(self, record, title):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': title,
            'res_model': record._name,
            'view_mode': 'form',
            'res_id': record.id,
        }

    def action_view_hold(self):
        return self._open_linked_record(self.hold_id, self.env._("Batch Hold"))

    def action_view_ncr(self):
        return self._open_linked_record(self.ncr_id, self.env._("Non-Conformance Report"))

    def action_view_capa(self):
        return self._open_linked_record(self.capa_id, self.env._("CAPA"))

    def action_create_reprocess(self):
        self.ensure_one()
        if self.state != 'failed':
            raise UserError(self.env._("Only a failed heat-treatment record can be reprocessed."))
        if self.has_reprocess:
            raise UserError(self.env._("%s already has a reprocess/retest run.", self.name))
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._("Reprocess / Retest Heat-Treatment"),
            'res_model': 'fp.heat.treatment.record',
            'view_mode': 'form',
            'context': {
                'default_reprocess_of_id': self.id,
                'default_process_id': self.process_id.id,
                'default_plant_id': self.plant_id.id,
                'default_line_id': self.line_id.id,
                'default_line': self.line,
                'default_product_tmpl_id': self.product_tmpl_id.id,
                'default_lot_id': self.lot_id.id,
                'default_equipment_id': self.equipment_id.id,
                'default_measurement_device_id': self.measurement_device_id.id,
                'default_production_ref': self.production_ref,
            },
        }


class FpHeatTreatmentReading(models.Model):
    """Timestamped temperature reading within a heat-treatment cycle."""

    _name = 'fp.heat.treatment.reading'
    _description = 'Heat-Treatment Temperature Reading'
    _order = 'record_id, reading_time asc, id asc'

    record_id = fields.Many2one(
        'fp.heat.treatment.record', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='record_id.company_id', store=True, index=True)
    reading_time = fields.Datetime(
        string='Reading time', required=True, default=fields.Datetime.now, index=True,
        help="Timestamp when this temperature reading was taken (must fall within cycle Start and End times).")
    temperature = fields.Float(string='Temperature (°C)')
    temperature_display = fields.Float(
        string='Temperature', compute='_compute_temp_display',
        inverse='_inverse_temp_display', digits=(16, 2),
        help="Measured product or equipment temperature in the company's display unit.")
    unit_label = fields.Char(compute='_compute_temp_display')
    stage_phase = fields.Selection(
        [('heating', 'Come-up / Heating'), ('holding', 'Holding'), ('cooling', 'Cooling')],
        string='Phase', required=True, default='holding',
        help="Cycle phase: critical limits and holding duration are validated on Holding-phase readings.")
    within_limit = fields.Boolean(
        string='Within limit', compute='_compute_within_limit', store=True,
        help="Checked if the temperature meets process limits (Come-up and Cooling are always within limit).")
    operator_id = fields.Many2one(
        'res.users', string='Recorded by', default=lambda self: self.env.user,
        help="User who recorded this temperature reading.")
    note = fields.Char(help="Optional observation for this reading.")
    state = fields.Selection(related='record_id.state')

    @api.depends('temperature')
    @api.depends_context('company')
    def _compute_temp_display(self):
        unit = self.env['fp.unit']
        for line in self:
            line.temperature_display = unit.temperature_to_display(line.temperature, line.company_id)
            line.unit_label = unit.unit_label('temperature', line.company_id)

    def _inverse_temp_display(self):
        unit = self.env['fp.unit']
        for line in self:
            line.temperature = unit.temperature_from_display(line.temperature_display, line.company_id)

    @api.depends('temperature', 'stage_phase', 'record_id.process_id.min_temp',
                 'record_id.process_id.has_max_temp', 'record_id.process_id.max_temp')
    def _compute_within_limit(self):
        for line in self:
            proc = line.record_id.process_id
            # Critical limits apply to the holding phase; come-up and cooling are naturally outside them.
            if not proc or line.stage_phase != 'holding':
                line.within_limit = True
                continue
            ok = line.temperature >= proc.min_temp
            if proc.has_max_temp and line.temperature > proc.max_temp:
                ok = False
            line.within_limit = ok

    @api.constrains('reading_time')
    def _check_reading_time(self):
        limit = fields.Datetime.now() + HEAT_FUTURE_TOLERANCE
        for line in self:
            if line.reading_time and line.reading_time > limit:
                raise ValidationError(self.env._("A temperature reading cannot be dated in the future."))

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.context.get('fp_heat_internal'):
            record_ids = {vals.get('record_id') for vals in vals_list if vals.get('record_id')}
            records = self.env['fp.heat.treatment.record'].browse(record_ids)
            if records.filtered(lambda r: r.state not in ('draft', 'in_progress')):
                raise UserError(self.env._("Temperature readings cannot be added to a completed record."))
        return super().create(vals_list)

    def write(self, vals):
        if self.filtered(lambda r: r.record_id.state not in ('draft', 'in_progress')) and not self.env.context.get('fp_heat_internal'):
            raise UserError(self.env._("Temperature readings of a completed record cannot be changed."))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_locked(self):
        if self.filtered(lambda r: r.record_id.state not in ('draft', 'in_progress')):
            raise UserError(self.env._("Temperature readings of a completed record cannot be deleted."))