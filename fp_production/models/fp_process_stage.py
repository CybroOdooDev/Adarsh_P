# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.tools import sql

from .mrp_production import RUNNING_STATES, production_workflow, production_workflow_active

QC_TRIGGERS = [('start', 'When the stage starts'), ('end', 'Before the stage completes')]

STAGE_STATES = [('pending', 'Pending'), ('in_progress', 'In Progress'), ('done', 'Done')]
# Written only by the workflow.
STAGE_WORKFLOW_FIELDS = {'state', 'date_start', 'date_end', 'started_by_id', 'done_by_id', 'order_id',
                         'operation_id', 'sequence', 'target_yield_pct', 'output_manual'}
# Recorded by the operator while the stage runs.
STAGE_RUNNING_FIELDS = {'reading_ids', 'input_qty', 'output_qty', 'loss_reason_id', 'loss_note', 'waste_ids'}
# Stops of a stage: the Odoo work-center logs that are neither productive nor the performance loss.
STOP_LOSS_TYPES = ('availability', 'quality')


class FpProcessStage(models.Model):
    """One process stage of a manufacturing order (mixing, cooking, cooling...), copied from the recipe version.
    Stages run strictly in sequence."""

    _name = 'fp.process.stage'
    _inherit = ['mail.thread', 'fp.audit.mixin']
    _description = 'Production Process Stage'
    _order = 'order_id, sequence, id'
    _check_company_auto = True
    _fp_audit_fields = ('workcenter_id',)
    _fp_audit_state_field = 'state'

    def init(self):
        """Databases made before work centers replaced the production lines: the stage's old line (already
        holding work centers, see fp_base) is the work center it ran on."""
        super().init()
        cr = self.env.cr
        if sql.column_exists(cr, 'fp_process_stage', 'line_id'):
            cr.execute("UPDATE fp_process_stage SET workcenter_id = line_id WHERE line_id IS NOT NULL")
            cr.execute("ALTER TABLE fp_process_stage DROP COLUMN line_id")
        if sql.column_exists(cr, 'fp_process_stage', 'stage_template_id'):
            cr.execute("ALTER TABLE fp_process_stage DROP COLUMN stage_template_id")
        if (sql.column_exists(cr, 'fp_process_stage', 'recipe_stage_id')
                and sql.column_exists(cr, 'mrp_routing_workcenter', 'fp_recipe_stage_id')):
            # Recipe stages were replaced by operations (see fp_recipe): link each stage to the operation made
            # from its recipe stage when it has none.
            cr.execute("""
                UPDATE fp_process_stage ps SET operation_id = op.id
                  FROM mrp_routing_workcenter op
                 WHERE op.fp_recipe_stage_id = ps.recipe_stage_id AND ps.operation_id IS NULL
            """)

    order_id = fields.Many2one('mrp.production', string='Manufacturing order', required=True, ondelete='cascade',
                               index=True, readonly=True)
    sequence = fields.Integer(default=10, readonly=True)
    name = fields.Char(string='Stage', required=True, readonly=True)
    operation_id = fields.Many2one('mrp.routing.workcenter', string='Operation', readonly=True, ondelete='set null',
                                   help="The operation of the order's bill of materials this stage comes from.")
    workcenter_id = fields.Many2one(
        'mrp.workcenter', string='Production line', check_company=True, index='btree_not_null',
        domain="['|', ('company_id', '=', False), ('company_id', '=', company_id)]"
               " + (['|', ('plant_id', '=', False), ('plant_id', '=', plant_id)] if plant_id else [])",
        help="Production line the stage runs on: the order's production line, or else the recipe "
             "stage's. Line readiness (sanitation plans, detectors of fp_safety) and the allergen changeover rules "
             "(fp_recipe) are checked on it when the stage starts, and its downtime feeds the OEE.")
    instructions = fields.Html(related='operation_id.fp_instructions')
    expected_duration = fields.Float(string='Expected duration (min)', readonly=True)
    state = fields.Selection(STAGE_STATES, default='pending', required=True, readonly=True, tracking=True, index=True)
    date_start = fields.Datetime(string='Started on', readonly=True)
    date_end = fields.Datetime(string='Done on', readonly=True)
    duration = fields.Float(string='Duration (min)', compute='_compute_duration', store=True)
    started_by_id = fields.Many2one('res.users', string='Started by', readonly=True)
    done_by_id = fields.Many2one('res.users', string='Completed by', readonly=True)
    parameter_ids = fields.One2many('fp.process.stage.parameter', 'stage_id', string='Parameters', readonly=True)
    reading_ids = fields.One2many('fp.process.reading', 'stage_id', string='Readings')
    draft_reading_count = fields.Integer(compute='_compute_deviation_count', string='Readings to confirm')
    deviation_count = fields.Integer(string='Deviations', compute='_compute_deviation_count')
    plant_id = fields.Many2one(related='order_id.fp_plant_id', store=True, string='Plant')
    product_id = fields.Many2one(related='order_id.product_id', store=True, string='Product')
    lot_id = fields.Many2one(related='order_id.fp_lot_id', string='Batch')
    order_state = fields.Selection(related='order_id.state', string='Order status')
    company_id = fields.Many2one(related='order_id.company_id', store=True, index=True)
    can_start = fields.Boolean(compute='_compute_can_start')
    qc_template_id = fields.Many2one(
        'fp.quality.test.template', string='In-process check', readonly=True,
        help="QC template of the in-process check of this stage, from the recipe stage.")
    qc_trigger = fields.Selection(QC_TRIGGERS, string='Check when', readonly=True)
    qc_check_ids = fields.One2many('fp.quality.check', 'fp_stage_id', string='In-process checks')
    qc_state = fields.Selection(
        [('none', 'No check'), ('to_create', 'Not created yet'), ('pending', 'To do'), ('pass', 'Passed'),
         ('fail', 'Failed')], string='In-process check status', compute='_compute_qc_state')
    qc_check_count = fields.Integer(compute='_compute_qc_state', string='In-process check count')
    # yield and loss
    target_yield_pct = fields.Float(string='Expected yield (%)', readonly=True, default=100.0)
    uom_id = fields.Many2one(related='order_id.product_uom_id', string='Unit')
    shift = fields.Selection(related='order_id.fp_shift', store=True, string='Shift')
    input_qty = fields.Float(
        string='Input', digits='Product Unit',
        help="Quantity going into the stage: the output of the previous stage, or the ingredients of the order "
             "for the first stage. Filled when the stage starts; correct it if it differs.")
    expected_qty = fields.Float(string='Expected output', compute='_compute_yield', store=True,
                                digits='Product Unit')
    output_qty = fields.Float(
        string='Actual output', digits='Product Unit', compute='_compute_output_qty', store=True, readonly=False,
        help="Quantity that came out of the stage. Recording waste fills it as input minus waste; type the weighed "
             "quantity to replace it.")
    output_manual = fields.Boolean(
        string='Output entered by hand', readonly=True,
        help="The operator typed the output: recording waste no longer recalculates it.")
    yield_pct = fields.Float(string='Actual yield (%)', compute='_compute_yield', store=True, aggregator='avg')
    loss_qty = fields.Float(string='Loss vs expected', compute='_compute_yield', store=True, digits='Product Unit')
    yield_variance_pct = fields.Float(string='Shortfall (%)', compute='_compute_yield', store=True,
                                      aggregator='avg',
                                      help="How much the actual output is below the expected output, in percent.")
    loss_reason_required = fields.Boolean(compute='_compute_loss_reason_required')
    loss_reason_id = fields.Many2one('fp.loss.reason', string='Loss reason')
    loss_note = fields.Text(string='Loss explanation')
    # waste
    waste_ids = fields.One2many('fp.production.waste', 'stage_id', string='Waste')
    waste_qty = fields.Float(string='Waste', compute='_compute_waste', store=True, digits='Product Unit')
    reject_qty = fields.Float(string='Rejects', compute='_compute_waste', store=True, digits='Product Unit')
    currency_id = fields.Many2one(related='company_id.currency_id')
    waste_cost = fields.Monetary(string='Waste cost', compute='_compute_waste', store=True)
    # downtime and OEE
    downtime_ids = fields.One2many('mrp.workcenter.productivity', 'fp_stage_id', string='Time log', readonly=True)
    is_stopped = fields.Boolean(string='Stopped', compute='_compute_is_stopped')
    stop_count = fields.Integer(string='Stops', compute='_compute_oee', store=True)
    elapsed_minutes = fields.Float(string='Elapsed (min)', compute='_compute_oee', store=True)
    downtime_minutes = fields.Float(string='Downtime (min)', compute='_compute_oee', store=True)
    run_minutes = fields.Float(string='Run time (min)', compute='_compute_oee', store=True)
    good_qty = fields.Float(string='Good output', compute='_compute_oee', store=True, digits='Product Unit')
    availability_pct = fields.Float(string='Availability (%)', compute='_compute_oee', store=True,
                                    aggregator='avg', help="Run time ÷ elapsed time (stops excluded).")
    performance_pct = fields.Float(string='Performance (%)', compute='_compute_oee', store=True,
                                   aggregator='avg', help="Expected duration ÷ run time, at most 100%.")
    quality_pct = fields.Float(string='Quality (%)', compute='_compute_oee', store=True, aggregator='avg',
                               help="Good output (output minus rejects) ÷ output.")
    oee_pct = fields.Float(string='OEE (%)', compute='_compute_oee', store=True, aggregator='avg',
                           help="Availability × Performance × Quality.")

    @api.depends('date_start', 'date_end')
    def _compute_duration(self):
        for stage in self:
            if stage.date_start and stage.date_end:
                stage.duration = (stage.date_end - stage.date_start).total_seconds() / 60.0
            else:
                stage.duration = 0.0

    @api.depends('input_qty', 'waste_ids.qty', 'output_manual')
    def _compute_output_qty(self):
        """Mass balance while the stage runs: input minus the waste recorded, until the operator enters the
        weighed output."""
        for stage in self:
            if stage.state == 'in_progress' and not stage.output_manual and stage.waste_ids:
                stage.output_qty = max(stage._fp_balance_output(), 0.0)
            else:
                stage.output_qty = stage.output_qty

    def _fp_balance_output(self):
        self.ensure_one()
        return self.input_qty - sum(self.waste_ids.mapped('qty'))

    @api.depends('input_qty', 'output_qty', 'target_yield_pct')
    def _compute_yield(self):
        for stage in self:
            stage.expected_qty = stage.input_qty * stage.target_yield_pct / 100.0
            stage.yield_pct = stage.output_qty * 100.0 / stage.input_qty if stage.input_qty and stage.output_qty else 0.0
            shortfall = stage.expected_qty - stage.output_qty if stage.output_qty else 0.0
            stage.loss_qty = max(shortfall, 0.0)
            stage.yield_variance_pct = (max(shortfall, 0.0) * 100.0 / stage.expected_qty
                                        if stage.expected_qty and stage.output_qty else 0.0)

    @api.depends('yield_variance_pct', 'company_id.fp_yield_tolerance_pct')
    def _compute_loss_reason_required(self):
        for stage in self:
            tolerance = (stage.company_id or self.env.company).fp_yield_tolerance_pct
            stage.loss_reason_required = stage.yield_variance_pct > tolerance + 1e-6

    @api.depends('waste_ids.qty', 'waste_ids.quality_loss', 'waste_ids.total_cost')
    def _compute_waste(self):
        for stage in self:
            stage.waste_qty = sum(stage.waste_ids.mapped('qty'))
            stage.reject_qty = sum(stage.waste_ids.filtered('quality_loss').mapped('qty'))
            stage.waste_cost = sum(stage.waste_ids.mapped('total_cost'))

    def _fp_stops(self):
        return self.downtime_ids.filtered(lambda log: log.loss_type in STOP_LOSS_TYPES)

    @api.depends('downtime_ids.date_end', 'downtime_ids.loss_type')
    def _compute_is_stopped(self):
        for stage in self:
            stage.is_stopped = bool(stage._fp_stops().filtered(lambda log: not log.date_end))

    @api.depends('state', 'date_start', 'date_end', 'expected_duration', 'output_qty', 'reject_qty',
                 'downtime_ids.date_start', 'downtime_ids.date_end', 'downtime_ids.loss_type')
    def _compute_oee(self):
        for stage in self:
            stops = stage._fp_stops()
            stage.stop_count = len(stops)
            stage.downtime_minutes = sum(
                (log.date_end - log.date_start).total_seconds() / 60.0 for log in stops if log.date_end)
            if stage.state != 'done' or not stage.date_start or not stage.date_end:
                stage.update({'elapsed_minutes': 0.0, 'run_minutes': 0.0, 'good_qty': 0.0, 'availability_pct': 0.0,
                              'performance_pct': 0.0, 'quality_pct': 0.0, 'oee_pct': 0.0})
                continue
            elapsed = max((stage.date_end - stage.date_start).total_seconds() / 60.0, 0.0)
            run = max(elapsed - stage.downtime_minutes, 0.0)
            availability = run / elapsed if elapsed else 1.0
            if not stage.expected_duration:
                performance = 1.0
            else:
                performance = min(stage.expected_duration / run, 1.0) if run else 1.0
            good = max(stage.output_qty - stage.reject_qty, 0.0)
            quality = good / stage.output_qty if stage.output_qty else 0.0
            stage.update({
                'elapsed_minutes': elapsed, 'run_minutes': run, 'good_qty': good,
                'availability_pct': availability * 100.0, 'performance_pct': performance * 100.0,
                'quality_pct': quality * 100.0, 'oee_pct': availability * performance * quality * 100.0,
            })

    @api.depends('qc_template_id', 'qc_check_ids.state')
    def _compute_qc_state(self):
        for stage in self:
            checks = stage.sudo().qc_check_ids.filtered(lambda c: c.state != 'cancel')
            stage.qc_check_count = len(checks)
            if not stage.qc_template_id and not checks:
                stage.qc_state = 'none'
            elif not checks:
                stage.qc_state = 'to_create'
            elif checks.filtered(lambda c: c.state in ('draft', 'in_progress')):
                stage.qc_state = 'pending'
            elif checks.sorted('id')[-1].state == 'pass':
                stage.qc_state = 'pass'
            else:
                stage.qc_state = 'fail'

    @api.depends('reading_ids.result', 'reading_ids.state')
    def _compute_deviation_count(self):
        for stage in self:
            confirmed = stage.reading_ids.filtered(lambda r: r.state == 'confirmed')
            stage.deviation_count = len(confirmed.filtered(lambda r: r.result == 'deviation'))
            stage.draft_reading_count = len(stage.reading_ids) - len(confirmed)

    @api.depends('state', 'order_id.state', 'order_id.fp_stage_ids.state')
    def _compute_can_start(self):
        for stage in self:
            stage.can_start = (stage.state == 'pending' and stage.order_id.state in RUNNING_STATES
                               and not stage._fp_previous_open())

    def _fp_previous_open(self):
        """Earlier stages of the order that are not done yet."""
        self.ensure_one()
        return self.order_id.fp_stage_ids.filtered(
            lambda s: (s.sequence, s.id) < (self.sequence, self.id) and s.state != 'done')

    @api.depends('order_id.name', 'name', 'sequence')
    def _compute_display_name(self):
        for stage in self:
            stage.display_name = f"{stage.order_id.name or ''} · {stage.name or ''}"

    # ------------------------------------------------------------------
    # ORM
    # ------------------------------------------------------------------
    @api.model
    def _fp_create_from_version(self, order, version):
        """Copy the stages of a recipe version (the operations of its bill of materials), with their parameter
        limits, onto an order."""
        vals_list = []
        for operation in version.stage_ids.sorted(lambda s: (s.sequence, s.id)):
            vals_list.append({
                'order_id': order.id, 'sequence': operation.sequence, 'name': operation.name,
                'operation_id': operation.id,
                'workcenter_id': (order.fp_workcenter_id or operation.workcenter_id).id,
                'expected_duration': operation.time_cycle_manual,
                'target_yield_pct': operation.fp_target_yield_pct or 100.0,
                'qc_template_id': operation.fp_qc_template_id.id,
                'qc_trigger': (operation.fp_qc_trigger or 'end') if operation.fp_qc_template_id else False,
                'parameter_ids': [(0, 0, {
                    'sequence': index, 'parameter_id': param.parameter_id.id,
                    'min_value': param.min_value, 'max_value': param.max_value,
                    'target_value': param.target_value, 'is_ccp': param.is_ccp,
                }) for index, param in enumerate(operation.fp_stage_parameter_ids)],
            })
        with production_workflow():
            return self.sudo().create(vals_list)

    @api.model_create_multi
    def create(self, vals_list):
        if not production_workflow_active():
            raise UserError(self.env._("Stages come from the recipe version when the manufacturing order is confirmed."))
        return super().create(vals_list)

    def write(self, vals):
        if not production_workflow_active():
            if STAGE_WORKFLOW_FIELDS & set(vals) or 'parameter_ids' in vals:
                raise UserError(self.env._("Process stages change only through their buttons."))
            # readings, output, loss and waste are recorded from the stage form while it runs
            changed = set(vals) - STAGE_RUNNING_FIELDS
            if changed and self.filtered(lambda s: s.state != 'pending' or s.order_id.state in ('done', 'cancel')):
                raise UserError(self.env._("Only a stage that has not started can be changed."))
            if STAGE_RUNNING_FIELDS & set(vals) and self.filtered(lambda s: s.state != 'in_progress'):
                raise UserError(self.env._(
                    "Readings, output, losses and waste are recorded while the stage is in progress."))
            if {'input_qty', 'output_qty'} & set(vals) and any(
                    (vals.get(f) or 0.0) < 0 for f in ('input_qty', 'output_qty')):
                raise UserError(self.env._("Quantities cannot be negative."))
        result = super().write(vals)
        if 'output_qty' in vals and 'output_manual' not in vals and not production_workflow_active():
            # a value different from input minus waste was typed: keep it when the waste changes later
            for stage in self:
                typed = not stage.waste_ids or abs(stage.output_qty - max(stage._fp_balance_output(), 0.0)) > 1e-6
                if typed != stage.output_manual:
                    stage._fp_set({'output_manual': typed})
        return result

    def unlink(self):
        if not production_workflow_active():
            raise UserError(self.env._("Process stages cannot be deleted."))
        return super().unlink()

    def _fp_set(self, vals):
        with production_workflow():
            self.write(vals)

    # ------------------------------------------------------------------
    # Workflow
    # ------------------------------------------------------------------
    def action_start(self):
        """Start the stage: the order is running, the earlier stages are done, the stage gate passes."""
        for stage in self:
            if stage.state != 'pending':
                raise UserError(self.env._("Stage %s has already started.", stage.display_name))
            if stage.order_id.state not in RUNNING_STATES:
                raise UserError(self.env._("Confirm the manufacturing order before starting its stages."))
            stage._fp_raise_if_held()
            previous = stage._fp_previous_open()
            if previous:
                raise UserError(self.env._(
                    "Stages run in sequence: complete %(previous)s before starting %(stage)s.",
                    previous=previous[:1].name, stage=stage.name))
            self.env['fp.gate'].enforce('stage_start', stage)
            now = fields.Datetime.now()
            vals = {'state': 'in_progress', 'date_start': now, 'started_by_id': self.env.user.id}
            if not stage.input_qty:
                vals['input_qty'] = stage._fp_default_input_qty()
            stage._fp_set(vals)
            stage.order_id._fp_stage_started(stage)
            stage._fp_open_log(now)
            if stage.qc_trigger == 'start':
                stage._fp_create_qc_check()
        return True

    def _fp_create_qc_check(self):
        """The in-process QC check of the stage (fp_base), on the batch lot."""
        self.ensure_one()
        order = self.order_id
        check = self.env['fp.quality.check'].sudo().create({
            'check_type': 'in_process', 'template_id': self.qc_template_id.id, 'product_id': order.product_id.id,
            'lot_id': order.fp_lot_id.id, 'lot_qty': order.product_qty, 'origin': order.name, 'stage': self.name,
            'company_id': order.company_id.id, 'fp_production_id': order.id, 'fp_stage_id': self.id,
        })
        self.message_post(body=self.env._("In-process check %s created.", check.name))
        return check

    def action_confirm_readings(self):
        """Confirm every draft reading of the stage."""
        self.reading_ids.filtered(lambda r: r.state == 'draft').action_confirm()
        return True

    def _fp_readings_confirmed(self):
        """Once every parameter has a confirmed reading, the in-process check of the stage end is created, so
        it can be done before completing the stage."""
        for stage in self.filtered(lambda s: s.state == 'in_progress' and s.qc_state == 'to_create'
                                   and s.qc_trigger == 'end' and not s.order_id.fp_on_hold):
            if all(param.reading_ids.filtered(lambda r: r.state == 'confirmed') for param in stage.parameter_ids):
                stage._fp_create_qc_check()

    def action_complete(self):
        """Complete the stage: every parameter has a reading and the stage gate passes."""
        for stage in self:
            if stage.state != 'in_progress':
                raise UserError(self.env._("Only a stage in progress can be completed."))
            stage._fp_raise_if_held()
            drafts = stage.reading_ids.filtered(lambda r: r.state == 'draft')
            if drafts:
                raise UserError(self.env._(
                    "Confirm the readings of %(params)s before completing %(stage)s.",
                    params=', '.join(drafts.mapped('parameter_id.name')), stage=stage.name))
            missing = stage.parameter_ids.filtered(
                lambda p: not p.reading_ids.filtered(lambda r: r.state == 'confirmed'))
            if missing:
                raise UserError(self.env._(
                    "Record a reading of %(params)s before completing %(stage)s.",
                    params=', '.join(missing.mapped('parameter_id.name')), stage=stage.name))
            stage._fp_check_yield()
            if stage.qc_state == 'to_create':
                # the in-process check of the stage end: created now, the stage finishes once it is done
                check = stage._fp_create_qc_check()
                return {'type': 'ir.actions.client', 'tag': 'display_notification', 'params': {
                    'type': 'warning', 'sticky': False, 'title': self.env._("In-process check needed"),
                    'message': self.env._("Check %(check)s was created: record and validate it, then complete "
                                          "%(stage)s.", check=check.name, stage=stage.name),
                    'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'}}}
            if stage.qc_state == 'pending':
                raise UserError(self.env._(
                    "Validate the in-process check %(checks)s before completing %(stage)s.",
                    checks=', '.join(stage.qc_check_ids.filtered(
                        lambda c: c.state in ('draft', 'in_progress')).mapped('name')), stage=stage.name))
            self.env['fp.gate'].enforce('stage_complete', stage)
            now = fields.Datetime.now()
            stage._fp_set({'state': 'done', 'date_end': now, 'done_by_id': self.env.user.id})
            stage._fp_close_logs(now)
            stage._fp_log_performance_loss()
            stage.order_id._fp_stage_done(stage)
        return True

    def _fp_check_yield(self):
        """Before completing: not stopped, input and output entered, a loss reason when the output is short by
        more than the tolerance."""
        self.ensure_one()
        if self.is_stopped:
            raise UserError(self.env._("%s is stopped: restart it before completing it.", self.name))
        unit = self.uom_id.name or ''
        if self.input_qty <= 0:
            raise UserError(self.env._("Enter the input of %(stage)s (in %(unit)s) before completing it.",
                                       stage=self.name, unit=unit))
        if self.output_qty <= 0:
            raise UserError(self.env._("Enter the actual output of %(stage)s (in %(unit)s) before completing it.",
                                       stage=self.name, unit=unit))
        if self.loss_reason_required and not self.loss_reason_id:
            raise UserError(self.env._(
                "%(stage)s gave %(output).2f %(unit)s against %(expected).2f %(unit)s expected: %(short).1f%% short, "
                "more than the %(tolerance).1f%% tolerance. Choose a loss reason before completing it.",
                stage=self.name, output=self.output_qty, expected=self.expected_qty, unit=unit,
                short=self.yield_variance_pct, tolerance=self.company_id.fp_yield_tolerance_pct))

    def _fp_default_input_qty(self):
        """The output of the previous stage, or the ingredients of the order for the first stage."""
        self.ensure_one()
        previous = self.order_id.fp_stage_ids.filtered(
            lambda s: (s.sequence, s.id) < (self.sequence, self.id) and s.output_qty).sorted(
            lambda s: (s.sequence, s.id))[-1:]
        return previous.output_qty if previous else self.order_id._fp_ingredient_input_qty()

    # ------------------------------------------------------------------
    # Downtime: Odoo work-center time logs
    # ------------------------------------------------------------------
    def _fp_loss(self, loss_type, xmlid):
        loss = self.env.ref(xmlid, raise_if_not_found=False)
        return loss or self.env['mrp.workcenter.productivity.loss'].sudo().search(
            [('loss_type', '=', loss_type)], limit=1)

    def _fp_open_log(self, now, loss=None, description=False):
        """Start a time log on the stage's work center: productive time, or a stop with its reason."""
        self.ensure_one()
        if not self.workcenter_id:
            return self.env['mrp.workcenter.productivity']
        loss = loss or self._fp_loss('productive', 'mrp.block_reason7')
        return self.env['mrp.workcenter.productivity'].sudo().create({
            'workcenter_id': self.workcenter_id.id, 'company_id': self.company_id.id, 'loss_id': loss.id,
            'date_start': now, 'description': description, 'fp_stage_id': self.id, 'user_id': self.env.user.id,
        })

    def _fp_close_logs(self, now):
        self.sudo().downtime_ids.filtered(lambda log: not log.date_end).write({'date_end': now})

    def _fp_log_performance_loss(self):
        """Like a work order: run time beyond the expected duration is logged as a performance loss, cut from
        the end of the last productive log."""
        self.ensure_one()
        stage = self.sudo()
        excess = stage.run_minutes - stage.expected_duration
        if not stage.expected_duration or excess <= 0.01:
            return
        productive = stage.downtime_ids.filtered(lambda log: log.loss_type == 'productive' and log.date_end)
        last = productive.sorted('date_end')[-1:]
        loss = self._fp_loss('performance', 'mrp.block_reason4')
        if not last or not loss:
            return
        minutes = (last.date_end - last.date_start).total_seconds() / 60.0
        if minutes <= excess:
            last.loss_id = loss
        else:
            cut = last.date_end - timedelta(minutes=excess)
            last.copy({'date_start': cut, 'loss_id': loss.id, 'fp_stage_id': self.id})
            last.date_end = cut

    def action_open_stop(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': 'fp.stage.stop', 'view_mode': 'form',
                'target': 'new', 'name': self.env._("Stop %s", self.name),
                'context': {'default_stage_id': self.id}}

    def _fp_stop(self, loss, description=False, workcenter=None):
        """Stop the running stage with a blocking reason: the productive log closes and a stop log opens."""
        self.ensure_one()
        if self.state != 'in_progress':
            raise UserError(self.env._("Only a stage in progress can be stopped."))
        if self.is_stopped:
            raise UserError(self.env._("%s is already stopped.", self.name))
        if loss.loss_type not in STOP_LOSS_TYPES:
            raise UserError(self.env._("Choose a blocking reason (availability or quality loss)."))
        now = fields.Datetime.now()
        if workcenter and not self.workcenter_id:
            self._fp_set({'workcenter_id': workcenter.id})
        if not self.workcenter_id:
            raise UserError(self.env._("Choose the production line of %s to record its stop.", self.name))
        self._fp_close_logs(now)
        self._fp_open_log(now, loss=loss, description=description)
        self.message_post(body=self.env._("Stopped: %(reason)s%(note)s", reason=loss.name,
                                          note=f" ({description})" if description else ''))
        return True

    def action_restart(self):
        """Restart a stopped stage: the stop log closes and productive time starts again."""
        for stage in self:
            if not stage.is_stopped:
                raise UserError(self.env._("%s is not stopped.", stage.name))
            now = fields.Datetime.now()
            stops = stage._fp_stops().filtered(lambda log: not log.date_end)
            stops.sudo().write({'date_end': now})
            stage._fp_open_log(now)
            minutes = sum((now - log.date_start).total_seconds() / 60.0 for log in stops)
            stage.message_post(body=self.env._("Restarted after %(minutes).0f min (%(reason)s).", minutes=minutes,
                                               reason=', '.join(stops.mapped('loss_id.name'))))
        return True

    def action_view_waste(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('fp_production.fp_production_waste_action')
        action.update({'domain': [('stage_id', '=', self.id)],
                       'context': {'default_stage_id': self.id, 'default_order_id': self.order_id.id}})
        return action

    def _fp_previous_on_line(self):
        """The last stage of another order that ran on the same plant and work center before this one."""
        self.ensure_one()
        if not self.workcenter_id:
            return self.browse()
        return self.sudo().search([
            ('id', '!=', self.id), ('order_id', '!=', self.order_id.id), ('workcenter_id', '=', self.workcenter_id.id),
            ('plant_id', '=', self.plant_id.id), ('company_id', '=', self.company_id.id),
            ('state', 'in', ('in_progress', 'done')),
        ], order='date_start desc, id desc', limit=1)

    def _fp_line_cleaned_since(self, since):
        """A verified cleaning of the stage's work center (fp_safety) after ``since``. Without fp_safety there is no
        cleaning record, so nothing counts."""
        self.ensure_one()
        if 'fp.sanitation.log' not in self.env or not since:
            return False
        return bool(self.env['fp.sanitation.log'].sudo().search_count([
            ('state', '=', 'verified'), ('plant_id', '=', self.plant_id.id),
            '|', ('line_id', '=', self.workcenter_id.id), ('line_id', '=', False),
            ('end_date', '>=', since),
        ]))

    def action_open_override(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': 'fp.process.stage.override', 'view_mode': 'form',
                'target': 'new', 'name': self.env._("Start with override"),
                'context': {'default_stage_id': self.id}}

    def _fp_raise_if_held(self):
        self.ensure_one()
        if self.order_id.fp_on_hold:
            raise UserError(self.env._(
                "Batch %s is on hold after a deviation. QA must release the hold (Non-Conformances and CAPA › "
                "Open Holds) before production goes on.", self.order_id.fp_lot_id.name))

    def action_open_qc_check(self):
        self.ensure_one()
        check = self.qc_check_ids.filtered(lambda c: c.state != 'cancel').sorted('id')[-1:]
        if not check:
            raise UserError(self.env._("Stage %s has no in-process check yet.", self.name))
        return {'type': 'ir.actions.act_window', 'res_model': 'fp.quality.check', 'res_id': check.id,
                'view_mode': 'form', 'name': check.name}

    def action_open_stage(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id, 'view_mode': 'form',
                'name': self.display_name}


class FpProcessStageParameter(models.Model):
    """A parameter to record during a stage, with the recipe limits at confirmation. Limits are stored in the
    base unit (Celsius, kilogram) and shown in the company unit; a zero limit means no limit on that side."""

    _name = 'fp.process.stage.parameter'
    _description = 'Process Stage Parameter'
    _order = 'stage_id, sequence, id'

    stage_id = fields.Many2one('fp.process.stage', required=True, ondelete='cascade', index=True)
    sequence = fields.Integer(default=10)
    parameter_id = fields.Many2one('fp.qc.parameter', string='Parameter', required=True)
    quantity_kind = fields.Selection(related='parameter_id.quantity_kind')
    min_value = fields.Float(string='Min (base unit)', digits=(16, 4))
    max_value = fields.Float(string='Max (base unit)', digits=(16, 4))
    target_value = fields.Float(string='Target (base unit)', digits=(16, 4))
    is_ccp = fields.Boolean(string='CCP')
    unit_label = fields.Char(string='Unit', compute='_compute_display')
    limits_display = fields.Char(string='Limits', compute='_compute_display')
    reading_ids = fields.One2many('fp.process.reading', 'stage_parameter_id', string='Readings')
    last_value = fields.Float(string='Last reading', digits=(16, 4), compute='_compute_last')
    last_result = fields.Selection([('ok', 'In limits'), ('deviation', 'Deviation'), ('no_limit', 'No limits')],
                                   string='Last result', compute='_compute_last')
    company_id = fields.Many2one(related='stage_id.company_id', store=True)

    def _fp_to_display(self, value):
        return self.env['fp.unit'].to_display(self.quantity_kind, value, self.company_id)

    @api.depends('parameter_id.name')
    def _compute_display_name(self):
        for param in self:
            param.display_name = param.parameter_id.name or ''

    @api.depends('parameter_id', 'min_value', 'max_value', 'quantity_kind')
    @api.depends_context('company')
    def _compute_display(self):
        unit = self.env['fp.unit']
        for param in self:
            kind = param.quantity_kind
            param.unit_label = unit.unit_label(kind, param.company_id) or param.parameter_id.uom_name or ''
            if not param.min_value and not param.max_value:
                param.limits_display = self.env._("No limits")
                continue
            low = f"{param._fp_to_display(param.min_value):g}" if param.min_value else '-'
            high = f"{param._fp_to_display(param.max_value):g}" if param.max_value else '-'
            param.limits_display = f"{low} .. {high} {param.unit_label}".strip()

    @api.depends('reading_ids.value', 'reading_ids.result', 'reading_ids.state')
    def _compute_last(self):
        for param in self:
            last = param.reading_ids.filtered(lambda r: r.state == 'confirmed').sorted(lambda r: (r.date, r.id))[-1:]
            param.last_value = last.value
            param.last_result = last.result or False

    def _fp_judge(self, base_value):
        """In limits, deviation, or no limits for a value in the base unit."""
        self.ensure_one()
        if not self.min_value and not self.max_value:
            return 'no_limit'
        if (self.min_value and base_value < self.min_value) or (self.max_value and base_value > self.max_value):
            return 'deviation'
        return 'ok'
