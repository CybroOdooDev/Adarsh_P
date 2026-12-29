# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

VERIFIER_GROUPS = ('fp_safety.group_fp_food_safety', 'fp_base.group_fp_manager')
DETECTOR_LOCKED_STATES = ('done', 'verified', 'failed')
DETECTOR_DUE_SOON_HOURS = 1.0
# Clock skew tolerated between the tablet on the line and the server before a
# verification time counts as "in the future".
DETECTOR_FUTURE_TOLERANCE = timedelta(minutes=5)
# Detectors whose reject system and fail-safe devices must be challenged at every verification
# (reject confirmation, bin-full / bin-locked, low air pressure, belt stop).
DETECTOR_FAILSAFE_TYPES = ('metal_detector', 'xray')
TEST_POSITIONS = [
    ('leading', 'Leading edge'), ('middle', 'Middle'), ('trailing', 'Trailing edge'),
    ('aperture_centre', 'Aperture centre (no product)'), ('na', 'Not applicable'),
]


class MaintenanceEquipment(models.Model):
    _inherit = 'maintenance.equipment'

    fp_is_detector = fields.Boolean(
        string='Line detection equipment', tracking=True,
        help="Metal detector, X-ray system, or other contamination detector requiring periodic challenge verification.")
    fp_detector_type = fields.Selection(
        [('metal_detector', 'Metal detector'), ('xray', 'X-ray inspection system'),
         ('checkweigher', 'Checkweigher'), ('optical', 'Optical sorter'), ('other', 'Other')],
        string='Detector type', default='metal_detector', tracking=True,
        help="Category of contamination or weight detection equipment.")
    fp_line_id = fields.Many2one(
        'mrp.workcenter', string='Production line', check_company=True, tracking=True,
        domain="[('plant_id', '=', fp_plant_id)] if fp_plant_id else []",
        help="Production line where this detector operates.")
    fp_line = fields.Char(
        string='Production line (name)', compute='_compute_fp_line', store=True, readonly=False, tracking=True,
        help="Production line or area where this detector operates.")
    fp_verification_frequency = fields.Float(
        string='Verification every (hours)', default=4.0,
        help="Maximum hours allowed between two verified challenge tests.")
    fp_detector_responsible_id = fields.Many2one(
        'res.users', string='Verification responsible', tracking=True,
        help="Default user responsible for scheduling and overseeing detector verifications.")
    fp_detector_sample_ids = fields.One2many(
        'fp.detector.sample', 'equipment_id', string='Approved test samples', copy=True,
        help="Approved challenge test pieces/standards to be passed through this detector during verification.")
    fp_detector_verification_ids = fields.One2many(
        'fp.detector.verification', 'equipment_id', string='Verification records',
        help="Historical and active challenge verification records for this equipment.")
    fp_last_verification_date = fields.Datetime(
        string='Last verified', compute='_compute_fp_detector_verification', store=True,
        help="Date and time of the most recent verified passing challenge test.")
    fp_next_verification_date = fields.Datetime(
        string='Verification due', compute='_compute_fp_detector_verification', store=True, index=True,
        help="Next verification deadline calculated from the last verified test plus frequency.")
    fp_detector_state = fields.Selection(
        [('not_applicable', 'Not applicable'), ('never', 'Never verified'), ('verified', 'Verified'),
         ('due_soon', 'Due soon'), ('overdue', 'Overdue'), ('failed', 'Failed')],
        string='Verification status', compute='_compute_fp_detector_state',
        search='_search_fp_detector_state',
        help="Current verification compliance status (Verified, Due soon, Overdue, Failed, or Never verified).")
    fp_detector_verification_count = fields.Integer(compute='_compute_fp_detector_count')
    fp_detector_overdue_alerted = fields.Boolean(copy=False)

    @api.depends('fp_line_id.name')
    def _compute_fp_line(self):
        for equipment in self:
            if equipment.fp_line_id:
                equipment.fp_line = equipment.fp_line_id.name

    @api.constrains('fp_is_detector', 'fp_verification_frequency')
    def _check_fp_verification_frequency(self):
        for equipment in self:
            if equipment.fp_is_detector and equipment.fp_verification_frequency <= 0:
                raise ValidationError(self.env._("Verification frequency must be greater than zero hours."))

    def write(self, vals):
        # A detector whose last challenge test failed stays under control until a passing retest:
        # un-flagging it would silently remove it from the line-start and CCP gates.
        if 'fp_is_detector' in vals and not vals['fp_is_detector']:
            now = fields.Datetime.now()
            failed = self.filtered(lambda eq: eq.fp_is_detector and eq._fp_detector_state_on(now) == 'failed')
            if failed:
                raise UserError(self.env._(
                    "%s failed its last verification. Complete a passing retest before removing it "
                    "from line detection equipment.", ', '.join(failed.mapped('display_name'))))
        return super().write(vals)

    @api.depends('fp_is_detector', 'fp_detector_verification_ids.state',
                 'fp_detector_verification_ids.verification_date', 'fp_verification_frequency')
    def _compute_fp_detector_verification(self):
        for equipment in self:
            if not equipment.fp_is_detector:
                equipment.fp_last_verification_date = False
                equipment.fp_next_verification_date = False
                continue
            verified = equipment.fp_detector_verification_ids.filtered(lambda v: v.state == 'verified')
            latest = max(verified, key=lambda v: (v.verification_date, v.id), default=self.env['fp.detector.verification'])
            equipment.fp_last_verification_date = latest.verification_date or False
            if latest.verification_date and equipment.fp_verification_frequency > 0:
                equipment.fp_next_verification_date = latest.verification_date + timedelta(
                    hours=equipment.fp_verification_frequency)
            else:
                equipment.fp_next_verification_date = False

    def _compute_fp_detector_count(self):
        counts = dict(self.env['fp.detector.verification']._read_group(
            [('equipment_id', 'in', self.ids)], ['equipment_id'], ['__count']))
        for equipment in self:
            equipment.fp_detector_verification_count = counts.get(equipment, 0)

    @api.depends('fp_is_detector', 'fp_detector_verification_ids.state',
                 'fp_detector_verification_ids.verification_date', 'fp_next_verification_date')
    @api.depends_context('uid')
    def _compute_fp_detector_state(self):
        now = fields.Datetime.now()
        for equipment in self:
            equipment.fp_detector_state = equipment._fp_detector_state_on(now)

    def _fp_detector_state_on(self, now):
        self.ensure_one()
        if not self.fp_is_detector:
            return 'not_applicable'
        submitted = self.fp_detector_verification_ids.filtered(lambda v: v.state in ('verified', 'failed'))
        latest = max(submitted, key=lambda v: (v.verification_date, v.id), default=None)
        if not latest:
            return 'never'
        if latest.state == 'failed':
            return 'failed'
        due = self.fp_next_verification_date
        if not due or due < now:
            return 'overdue'
        if due <= now + timedelta(hours=DETECTOR_DUE_SOON_HOURS):
            return 'due_soon'
        return 'verified'

    def _search_fp_detector_state(self, operator, value):
        if operator not in ('=', '!=', 'in', 'not in'):
            raise UserError(self.env._("Unsupported search on Verification status."))
        now = fields.Datetime.now()
        wanted = {value} if isinstance(value, str) else set(value or [])
        candidates = self.sudo().with_context(active_test=False).search([])
        matching = candidates.filtered(lambda eq: eq._fp_detector_state_on(now) in wanted)
        return [('id', 'not in' if operator in ('!=', 'not in') else 'in', matching.ids)]

    @api.model
    def _fp_detectors_for(self, plant, line):
        """Active line detection equipment covering a plant and, when given, a line."""
        if not plant:
            return self.browse()
        detectors = self.sudo().search([
            ('fp_is_detector', '=', True),
            ('fp_plant_id', '=', plant.id),
        ])
        if hasattr(line, '_name'):
            line_name = line.name or ''
            return detectors.filtered(
                lambda eq: (not eq.fp_line_id and not eq.fp_line)
                or eq.fp_line_id == line
                or eq.fp_line == line_name
            )
        return detectors.filtered(
            lambda eq: (not eq.fp_line_id and not eq.fp_line)
            or eq.fp_line_id.name == (line or '')
            or eq.fp_line == (line or '')
        )

    def action_fp_new_detector_verification(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._("New Detector Verification"),
            'res_model': 'fp.detector.verification',
            'view_mode': 'form',
            'target': 'current',
            'context': {'default_equipment_id': self.id},
        }

    def action_fp_view_detector_verifications(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._("Detector Verifications"),
            'res_model': 'fp.detector.verification',
            'view_mode': 'list,form',
            'domain': [('equipment_id', '=', self.id)],
            'context': {'default_equipment_id': self.id},
        }

    @api.model
    def _cron_fp_detector_overdue_alerts(self):
        now = fields.Datetime.now()
        detectors = self.sudo().search([
            ('fp_is_detector', '=', True),
            ('fp_detector_overdue_alerted', '=', False),
        ])
        for equipment in detectors:
            if equipment._fp_detector_state_on(now) == 'overdue':
                body = self.env._(
                    "Line detection equipment %(name)s (line %(line)s) is overdue for verification.",
                    name=equipment.display_name, line=equipment.fp_line_id.display_name or equipment.fp_line or '-')
                self.env['fp.alert'].notify(
                    'detector_verification_overdue', equipment,
                    plant=equipment.fp_plant_id or None, body=body)
                equipment.fp_detector_overdue_alerted = True


class FpDetectorSample(models.Model):
    """Approved test sample / challenge piece for a line detection system."""

    _name = 'fp.detector.sample'
    _description = 'Line Detector Approved Test Sample'
    _order = 'equipment_id, sequence, id'

    equipment_id = fields.Many2one(
        'maintenance.equipment', string='Equipment', required=True, ondelete='cascade', index=True,
        domain="[('fp_is_detector', '=', True)]",
        help="Line detection equipment this approved test sample belongs to.")
    sequence = fields.Integer(default=10, help="Display and test order of this sample.")
    name = fields.Char(string='Test sample', required=True, help="e.g. Ferrous 2.0 mm, Stainless 3.0 mm")
    contaminant_type = fields.Selection(
        [('ferrous', 'Ferrous'), ('non_ferrous', 'Non-Ferrous'), ('stainless', 'Stainless Steel'),
         ('glass', 'Glass'), ('stone', 'Stone'), ('bone', 'Bone'), ('plastic', 'Dense Plastic'),
         ('weight', 'Weight Standard'), ('other', 'Other')],
        string='Contaminant type', required=True, default='ferrous',
        help="Type of contaminant or weight standard represented by this test piece.")
    specification = fields.Char(string='Specification / Size', help="e.g. 2.0 mm sphere, +/- 2 g")
    expected_result = fields.Selection(
        [('detect_reject', 'Detect and reject'),
         ('alarm_stop', 'Alarm / belt stop'),
         ('within_tolerance', 'Within tolerance')],
        string='Expected result', required=True, default='detect_reject',
        help="Required detector response for this test sample to pass verification.")
    test_position = fields.Selection(
        TEST_POSITIONS, string='Test position', default='middle',
        help="Where the test piece is placed in or on the pack. Codes of practice ask for leading edge, "
             "middle and trailing edge, passed with product, at the least sensitive orientation.")
    mandatory = fields.Boolean(default=True, help="Indicates whether this sample is mandatory during verification.")
    active = fields.Boolean(default=True, help="Uncheck to retire this test sample without deleting history.")
    company_id = fields.Many2one(related='equipment_id.company_id', store=True, index=True)


class FpDetectorVerification(models.Model):
    """Challenge verification record for line detection equipment (metal detector, X-ray, etc.)."""

    _name = 'fp.detector.verification'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'fp.audit.mixin']
    _description = 'Line Detector Verification'
    _order = 'verification_date desc, id desc'
    _check_company_auto = True
    _fp_audit_state_field = 'state'
    _fp_audit_fields = ('equipment_id', 'line_id', 'line', 'product_tmpl_id', 'lot_id', 'stage', 'result')

    name = fields.Char(copy=False, readonly=True, default='New', help="Unique verification reference number.")
    equipment_id = fields.Many2one(
        'maintenance.equipment', string='Detection equipment', required=True, index=True,
        ondelete='restrict', check_company=True, domain="[('fp_is_detector', '=', True)]",
        help="Line detection equipment being challenged and verified (must be in valid calibration).")
    detector_type = fields.Selection(
        related='equipment_id.fp_detector_type', store=True,
        help="Type of detection equipment from the selected equipment record.")
    plant_id = fields.Many2one(
        related='equipment_id.fp_plant_id', store=True, index='btree_not_null',
        help="Plant where the detection equipment is located.")
    line_id = fields.Many2one(
        'mrp.workcenter', string='Production line', check_company=True,
        domain="[('plant_id', '=', plant_id)] if plant_id else []",
        help="Production line being verified.")
    line = fields.Char(
        string='Production line (name)', compute='_compute_line', store=True, readonly=False,
        help="Production line being verified.")
    product_tmpl_id = fields.Many2one(
        'product.template', string='Product', domain="[('fp_is_food', '=', True)]",
        index='btree_not_null', check_company=True,
        help="Food product running on the line during this verification.")
    lot_id = fields.Many2one(
        'stock.lot', string='Batch / Lot', index='btree_not_null', check_company=True,
        domain="[('product_id.product_tmpl_id', '=', product_tmpl_id)] if product_tmpl_id else []",
        help="Production batch or lot associated with this verification; held automatically on failure.")
    batch_reference = fields.Char(
        string='Production / Batch ref',
        help="Optional external production or batch reference number.")
    verification_date = fields.Datetime(
        string='Verification time', required=True, default=fields.Datetime.now, index=True, copy=False,
        help="Date and time when the challenge test was performed (cannot be in the future).")
    stage = fields.Selection(
        [('startup', 'Start-up'), ('in_process', 'During production'),
         ('changeover', 'Product changeover'), ('end_of_run', 'End of production'),
         ('retest', 'Post-failure retest')],
        string='Verification stage', required=True, default='startup', tracking=True,
        help="Production stage at which this verification is performed (use Post-failure retest after a failure).")
    operator_id = fields.Many2one(
        'res.users', string='Tested by', required=True, default=lambda self: self.env.user, tracking=True,
        help="Operator who performed the challenge test.")
    submitted_by = fields.Many2one(
        'res.users', string='Submitted by', readonly=True, copy=False,
        help="User who submitted the completed challenge test.")
    submitted_date = fields.Datetime(
        string='Submitted on', readonly=True, copy=False,
        help="Timestamp when the verification was submitted.")
    verified_by = fields.Many2one(
        'res.users', string='Verified by', readonly=True, copy=False,
        help="Independent supervisor/QA user who verified and released the equipment.")
    verified_date = fields.Datetime(
        string='Verified on', readonly=True, copy=False,
        help="Timestamp when the verification was approved and released.")
    failsafe_required = fields.Boolean(compute='_compute_failsafe_required')
    failsafe_result = fields.Selection(
        [('pass', 'Pass'), ('fail', 'Fail')],
        string='Reject & fail-safe check', tracking=True, copy=False,
        help="Reject confirmation, reject bin full / locked, low air pressure and belt-stop alarms tested "
             "and working. Mandatory for metal detectors and X-ray systems.")
    state = fields.Selection(
        [('draft', 'In progress'), ('done', 'To verify'), ('verified', 'Verified'), ('failed', 'Failed')],
        default='draft', required=True, readonly=True, copy=False, tracking=True, index=True,
        help="Workflow stage: In progress -> To verify -> Verified (or Failed).")
    result = fields.Selection(
        [('pass', 'Pass'), ('fail', 'Fail')],
        compute='_compute_result', store=True, index=True,
        help="Overall verification outcome computed from all test sample lines and reject/fail-safe check.")
    all_results_filled = fields.Boolean(compute='_compute_all_results_filled')
    line_ids = fields.One2many(
        'fp.detector.verification.line', 'verification_id', string='Test sample results', copy=True,
        help="Individual challenge test results for each approved test sample.")
    previous_pass_id = fields.Many2one(
        'fp.detector.verification', string='Last passed verification', readonly=True, copy=False,
        help="Most recent verified passing test before this failure, used to trace affected lots.")
    affected_lot_ids = fields.Many2many(
        'stock.lot', 'fp_detector_verif_affected_lot_rel', 'verification_id', 'lot_id',
        string='Potentially affected lots', copy=False,
        help="Lots produced or tested since the last passed verification that may be affected by this failure.")
    hold_id = fields.Many2one(
        'fp.hold', string='Hold', readonly=True, copy=False, ondelete='set null',
        help="Quality hold automatically created when this verification failed.")
    ncr_id = fields.Many2one(
        'fp.ncr', string='NCR', readonly=True, copy=False, ondelete='set null',
        help="Non-Conformance Report automatically opened when this verification failed.")
    capa_id = fields.Many2one(
        'fp.capa', string='CAPA', readonly=True, copy=False, ondelete='set null',
        help="Corrective and Preventive Action linked to the failure NCR.")
    remarks = fields.Text(copy=False, help="Additional observations, retest notes, or corrective comments.")
    evidence_attachment_ids = fields.Many2many(
        'ir.attachment', 'fp_detector_verif_attachment_rel', 'verification_id', 'attachment_id',
        string='Supporting evidence', copy=False,
        help="Photos, strip charts, or signed forms supporting this verification.")
    company_id = fields.Many2one(
        'res.company', required=True, index=True, default=lambda self: self.env.company)

    @api.depends('line_ids.passed', 'failsafe_result')
    def _compute_result(self):
        for rec in self:
            if not rec.line_ids or rec.failsafe_result == 'fail':
                rec.result = 'fail'
            elif all(line.passed for line in rec.line_ids):
                rec.result = 'pass'
            else:
                rec.result = 'fail'

    @api.depends('line_ids.actual_result')
    def _compute_all_results_filled(self):
        for rec in self:
            rec.all_results_filled = bool(rec.line_ids) and all(
                line.actual_result for line in rec.line_ids)

    @api.depends('equipment_id.fp_detector_type')
    def _compute_failsafe_required(self):
        for rec in self:
            rec.failsafe_required = rec.equipment_id.fp_detector_type in DETECTOR_FAILSAFE_TYPES

    @api.constrains('equipment_id')
    def _check_is_detector(self):
        for rec in self:
            if rec.equipment_id and not rec.equipment_id.fp_is_detector:
                raise ValidationError(self.env._(
                    "%s is not configured as line detection equipment.", rec.equipment_id.display_name))

    @api.constrains('verification_date')
    def _check_verification_date(self):
        limit = fields.Datetime.now() + DETECTOR_FUTURE_TOLERANCE
        for rec in self:
            if rec.verification_date and rec.verification_date > limit:
                raise ValidationError(self.env._("A detector verification cannot be dated in the future."))

    @api.constrains('lot_id', 'product_tmpl_id')
    def _check_lot_product(self):
        for rec in self:
            if rec.lot_id and rec.product_tmpl_id and rec.lot_id.product_id.product_tmpl_id != rec.product_tmpl_id:
                raise ValidationError(self.env._(
                    "Lot %(lot)s is not a lot of %(product)s.",
                    lot=rec.lot_id.display_name, product=rec.product_tmpl_id.display_name))

    @api.depends('line_id.name')
    def _compute_line(self):
        for rec in self:
            if rec.line_id:
                rec.line = rec.line_id.name

    @api.onchange('equipment_id')
    def _onchange_equipment_id(self):
        if not self.equipment_id:
            return
        if not self.line_id and self.equipment_id.fp_line_id:
            self.line_id = self.equipment_id.fp_line_id
        if not self.line:
            self.line = self.equipment_id.fp_line
        self.line_ids = [fields.Command.clear()] + [
            fields.Command.create(self._prepare_line_vals(sample))
            for sample in self.equipment_id.fp_detector_sample_ids.filtered('active')
        ]

    @api.onchange('product_tmpl_id')
    def _onchange_product_tmpl_id(self):
        if self.lot_id and self.product_tmpl_id and self.lot_id.product_id.product_tmpl_id != self.product_tmpl_id:
            self.lot_id = False

    @api.model
    def _prepare_line_vals(self, sample):
        return {
            'sample_id': sample.id,
            'sequence': sample.sequence,
            'name': sample.name,
            'contaminant_type': sample.contaminant_type,
            'specification': sample.specification,
            'expected_result': sample.expected_result,
            'test_position': sample.test_position,
            'mandatory': sample.mandatory,
        }

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', 'New') in ('New', False):
                vals['name'] = self.env['ir.sequence'].next_by_code('fp.detector.verification') or 'New'
            if vals.get('equipment_id'):
                eq = self.env['maintenance.equipment'].browse(vals['equipment_id'])
                if not vals.get('line_id') and eq.fp_line_id:
                    vals['line_id'] = eq.fp_line_id.id
                if not vals.get('line') and eq.fp_line:
                    vals['line'] = eq.fp_line
        records = super().create(vals_list)
        for rec in records.filtered(lambda r: not r.line_ids and r.equipment_id.fp_detector_sample_ids):
            self.env['fp.detector.verification.line'].create([
                dict(rec._prepare_line_vals(sample), verification_id=rec.id)
                for sample in rec.equipment_id.fp_detector_sample_ids.filtered('active')
            ])
        return records

    def write(self, vals):
        allowed_when_locked = {'remarks', 'evidence_attachment_ids', 'affected_lot_ids'}
        if not self.env.context.get('fp_detector_internal'):
            locked = self.filtered(lambda r: r.state in DETECTOR_LOCKED_STATES)
            if locked and (set(vals) - allowed_when_locked):
                raise UserError(self.env._(
                    "A completed detector verification is a record and cannot be changed. Create a new verification."))
            # The bracket of potentially affected lots is a QA decision once the failure is recorded.
            if locked and 'affected_lot_ids' in vals and not self._fp_is_verifier():
                raise UserError(self.env._(
                    "Only a Food Safety Admin or a Food Processing Manager can change the affected lots."))
        return super().write(vals)

    def _fp_is_verifier(self):
        return self.env.su or any(self.env.user.has_group(xmlid) for xmlid in VERIFIER_GROUPS)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_locked(self):
        if self.filtered(lambda r: r.state != 'draft'):
            raise UserError(self.env._("Only a detector verification in progress can be deleted."))

    # ----- workflow actions ----------------------------------------------

    def _check_equipment_ready_for_test(self):
        self.ensure_one()
        eq = self.equipment_id
        if not eq.fp_is_detector:
            raise UserError(self.env._("%s is not configured as line detection equipment.", eq.display_name))
        if eq.fp_calibration_required:
            cal_state = eq._fp_calibration_state_on(fields.Date.context_today(self))
            if cal_state in ('never', 'overdue', 'failed'):
                raise UserError(self.env._(
                    "%(equipment)s is not in calibration (%(state)s). Calibrate it before running verification.",
                    equipment=eq.display_name,
                    state=dict(eq._fields['fp_calibration_state'].selection)[cal_state]))
        if self.env.user.has_group('fp_safety.group_fp_safety_hygiene'):
            pending = eq._fp_hygiene_pending_requests()
            if pending:
                raise UserError(self.env._(
                    "%(equipment)s was maintained (%(request)s) and has no verified hygiene sign-off yet.",
                    equipment=eq.display_name, request=pending[0].display_name))

    def _check_samples_complete(self):
        """Every mandatory approved test piece of the detector must be challenged."""
        self.ensure_one()
        approved = self.equipment_id.fp_detector_sample_ids.filtered(lambda s: s.active and s.mandatory)
        if not approved:
            raise UserError(self.env._(
                "%s has no approved mandatory test sample. Configure the certified test pieces on the "
                "equipment before verifying it.", self.equipment_id.display_name))
        missing = approved - self.line_ids.sample_id
        if missing:
            raise UserError(self.env._(
                "These approved mandatory test samples were not challenged:\n%s",
                '\n'.join(missing.mapped('name'))))

    def _check_retest_after_failure(self):
        """After a failed challenge test, the next test must be a post-failure retest."""
        self.ensure_one()
        if self.stage != 'retest' and self.equipment_id._fp_detector_state_on(fields.Datetime.now()) == 'failed':
            raise UserError(self.env._(
                "The last verification of %s failed. Record this check as a post-failure retest.",
                self.equipment_id.display_name))

    def action_submit(self):
        for rec in self:
            if rec.state != 'draft':
                raise UserError(self.env._("Only a verification in progress can be submitted."))
            rec._check_equipment_ready_for_test()
            if not rec.line_ids:
                raise UserError(self.env._("Record at least one test sample result before submitting."))
            rec._check_samples_complete()
            rec._check_retest_after_failure()
            missing = rec.line_ids.filtered(lambda l: not l.actual_result)
            if missing:
                raise UserError(self.env._(
                    "Record actual results for all test samples:\n%s",
                    '\n'.join(missing.mapped('name'))))
            submit_vals = {'submitted_by': self.env.user.id, 'submitted_date': fields.Datetime.now()}
            if rec.result == 'fail':
                rec.with_context(fp_detector_internal=True).write(dict(submit_vals, state='failed'))
                rec._fp_handle_failure()
            else:
                rec.with_context(fp_detector_internal=True).write(dict(submit_vals, state='done'))
        return True

    def action_verify(self):
        if not self._fp_is_verifier():
            raise UserError(self.env._("Only a Food Safety Admin or a Food Processing Manager can verify this."))
        for rec in self:
            if rec.state != 'done':
                raise UserError(self.env._("Only a submitted passing verification can be verified."))
            if self.env.user in (rec.operator_id | rec.submitted_by):
                raise UserError(self.env._("A second person must verify the detector check."))
            open_fail = self.search([
                ('equipment_id', '=', rec.equipment_id.id),
                ('state', '=', 'failed'),
                ('id', '!=', rec.id),
                ('ncr_id', '!=', False),
                ('ncr_id.state', '!=', 'closed'),
            ], order='verification_date desc, id desc', limit=1)
            if open_fail:
                raise UserError(self.env._(
                    "Equipment %(eq)s cannot be released until NCR %(ncr)s from failed verification %(ver)s is closed.",
                    eq=rec.equipment_id.display_name, ncr=open_fail.ncr_id.name, ver=open_fail.name))
            rec.with_context(fp_detector_internal=True).write({
                'state': 'verified',
                'verified_by': self.env.user.id,
                'verified_date': fields.Datetime.now(),
            })
            rec.equipment_id.sudo().write({'fp_detector_overdue_alerted': False})
        return True

    def _find_affected_lots(self, previous_pass):
        self.ensure_one()
        since = previous_pass.verification_date if previous_pass else (self.verification_date - timedelta(hours=24))
        domain = [
            ('company_id', '=', self.company_id.id),
            ('create_date', '>=', since),
            ('create_date', '<=', self.verification_date),
        ]
        if self.product_tmpl_id:
            domain.append(('product_id.product_tmpl_id', '=', self.product_tmpl_id.id))
        else:
            domain.append(('product_id.product_tmpl_id.fp_is_food', '=', True))
        lots = self.env['stock.lot'].sudo().search(domain)
        if self.lot_id:
            lots |= self.lot_id
        return lots

    def _fp_handle_failure(self):
        """Place hold, open NCR/CAPA, identify bracketed lots, and send critical alert."""
        self.ensure_one()
        previous_pass = self.search([
            ('equipment_id', '=', self.equipment_id.id),
            ('state', '=', 'verified'),
            ('id', '!=', self.id),
            ('verification_date', '<=', self.verification_date),
        ], order='verification_date desc, id desc', limit=1)
        affected_lots = self._find_affected_lots(previous_pass)

        failed_samples = ', '.join(self.line_ids.filtered(lambda l: not l.passed).mapped('name'))
        if self.failsafe_result == 'fail':
            failed_samples = ', '.join(filter(None, [failed_samples, self.env._("reject / fail-safe system")]))
        note = self.env._(
            "Detector verification %(ver)s failed on %(eq)s (line %(line)s). Failed samples: %(samples)s.",
            ver=self.name, eq=self.equipment_id.display_name,
            line=self.line or '-', samples=failed_samples or '-')

        hold = self.env['fp.hold'].create_hold(
            lot=self.lot_id or None,
            reason_code='detector_failure',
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
                "Isolate and re-inspect all products produced since last passed verification (%(prev)s). "
                "Service %(eq)s and complete a passing retest verification before line restart.",
                prev=previous_pass.name if previous_pass else self.env._("last 24h"),
                eq=self.equipment_id.display_name)
            capa = hold.ncr_id._fp_open_capa(action_text, self.equipment_id.fp_detector_responsible_id)

        self.sudo().with_context(fp_detector_internal=True).write({
            'previous_pass_id': previous_pass.id,
            'affected_lot_ids': [(6, 0, affected_lots.ids)],
            'hold_id': hold.id,
            'ncr_id': hold.ncr_id.id,
            'capa_id': capa.id,
        })
        self.message_post(body=note)
        self.env['fp.alert'].notify(
            'detector_verification_failed', self, plant=self.plant_id or None, body=note)

    def action_hold_affected_lots(self):
        """Place detector_failure holds on all potentially affected lots without an open hold."""
        if not self._fp_is_verifier():
            raise UserError(self.env._(
                "Only a Food Safety Admin or a Food Processing Manager can hold the affected lots."))
        for rec in self:
            if rec.state != 'failed':
                raise UserError(self.env._("Only a failed verification can hold affected lots."))
            if not rec.affected_lot_ids:
                raise UserError(self.env._("No potentially affected lots are listed."))
            note = self.env._(
                "Potentially affected by failed detector verification %(ver)s on %(eq)s.",
                ver=rec.name, eq=rec.equipment_id.display_name)
            for lot in rec.affected_lot_ids:
                already_held = lot.fp_hold_ids.filtered(
                    lambda h: h.state == 'open' and h.reason_id.code == 'detector_failure')
                if not already_held:
                    self.env['fp.hold'].create_hold(
                        lot=lot, reason_code='detector_failure', source_module='fp_safety',
                        note=note, plant=rec.plant_id or None)
        return True

    def _open_linked_record(self, record, title):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': title,
            'res_model': record._name,
            'view_mode': 'form',
            'res_id': record.id,
        }

    def action_view_equipment(self):
        return self._open_linked_record(self.equipment_id, self.env._("Detection Equipment"))

    def action_view_hold(self):
        return self._open_linked_record(self.hold_id, self.env._("Equipment Hold"))

    def action_view_ncr(self):
        return self._open_linked_record(self.ncr_id, self.env._("Non-Conformance Report"))

    def action_view_capa(self):
        return self._open_linked_record(self.capa_id, self.env._("CAPA"))


class FpDetectorVerificationLine(models.Model):
    """Individual test sample challenge result within a detector verification."""

    _name = 'fp.detector.verification.line'
    _description = 'Line Detector Verification Sample Line'
    _order = 'verification_id, sequence, id'

    verification_id = fields.Many2one(
        'fp.detector.verification', required=True, ondelete='cascade', index=True)
    sample_id = fields.Many2one('fp.detector.sample', string='Approved sample', ondelete='set null')
    sequence = fields.Integer(default=10)
    name = fields.Char(string='Test sample', required=True, help="Name of the challenge test sample.")
    contaminant_type = fields.Selection(
        [('ferrous', 'Ferrous'), ('non_ferrous', 'Non-Ferrous'), ('stainless', 'Stainless Steel'),
         ('glass', 'Glass'), ('stone', 'Stone'), ('bone', 'Bone'), ('plastic', 'Dense Plastic'),
         ('weight', 'Weight Standard'), ('other', 'Other')],
        string='Contaminant', required=True, default='ferrous',
        help="Contaminant or weight standard tested by this line.")
    specification = fields.Char(string='Specification', help="Size or tolerance specification of the test piece.")
    expected_result = fields.Selection(
        [('detect_reject', 'Detect and reject'),
         ('alarm_stop', 'Alarm / belt stop'),
         ('within_tolerance', 'Within tolerance')],
        string='Expected result', required=True, default='detect_reject',
        help="Required response from the detector for this challenge test.")
    test_position = fields.Selection(
        TEST_POSITIONS, string='Test position',
        help="Pack placement used during the challenge test (leading, middle, trailing, etc.).")
    actual_result = fields.Selection(
        [('detected_rejected', 'Detected & Rejected'),
         ('detected_not_rejected', 'Detected, Not Rejected'),
         ('not_detected', 'Not Detected'),
         ('within_tolerance', 'Within Tolerance'),
         ('out_of_tolerance', 'Out of Tolerance')],
        string='Actual result', copy=False,
        help="Observed result when the test sample was passed through the equipment.")
    mandatory = fields.Boolean(default=True)
    passed = fields.Boolean(
        string='Pass', compute='_compute_passed', store=True,
        help="Automatically checked when the actual result meets the expected result.")
    note = fields.Char(copy=False, help="Optional observation or remark for this test sample.")
    state = fields.Selection(related='verification_id.state')

    @api.depends('expected_result', 'actual_result')
    def _compute_passed(self):
        for line in self:
            if not line.actual_result:
                line.passed = False
            elif line.expected_result == 'detect_reject':
                line.passed = line.actual_result == 'detected_rejected'
            elif line.expected_result == 'alarm_stop':
                line.passed = line.actual_result in ('detected_rejected', 'detected_not_rejected')
            elif line.expected_result == 'within_tolerance':
                line.passed = line.actual_result == 'within_tolerance'
            else:
                line.passed = False

    @api.onchange('expected_result')
    def _onchange_expected_result(self):
        tolerance_vals = ('within_tolerance', 'out_of_tolerance')
        if self.expected_result == 'within_tolerance' and self.actual_result not in tolerance_vals:
            self.actual_result = False
        elif self.expected_result in ('detect_reject', 'alarm_stop') and self.actual_result in tolerance_vals:
            self.actual_result = False

    @api.constrains('expected_result', 'actual_result')
    def _check_actual_result_matches_expected(self):
        tolerance_vals = ('within_tolerance', 'out_of_tolerance')
        detection_vals = ('detected_rejected', 'detected_not_rejected', 'not_detected')
        for line in self:
            if not line.actual_result:
                continue
            if line.expected_result == 'within_tolerance' and line.actual_result not in tolerance_vals:
                raise ValidationError(self.env._(
                    "For 'Within tolerance', actual result must be 'Within Tolerance' or 'Out of Tolerance'."))
            if line.expected_result in ('detect_reject', 'alarm_stop') and line.actual_result not in detection_vals:
                raise ValidationError(self.env._(
                    "For detection/alarm checks, actual result must be a detection status."))

    @api.model_create_multi
    def create(self, vals_list):
        verification_ids = {vals.get('verification_id') for vals in vals_list if vals.get('verification_id')}
        verifications = self.env['fp.detector.verification'].browse(verification_ids)
        if verifications.filtered(lambda v: v.state != 'draft'):
            raise UserError(self.env._("Test samples cannot be added to a submitted verification."))
        return super().create(vals_list)

    def write(self, vals):
        if self.filtered(lambda l: l.verification_id.state != 'draft') and (
                {'sample_id', 'name', 'expected_result', 'actual_result', 'mandatory',
                 'test_position', 'contaminant_type', 'verification_id'} & set(vals)):
            raise UserError(self.env._("Test sample results of a submitted verification cannot be changed."))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_submitted(self):
        if self.filtered(lambda l: l.verification_id.state != 'draft'):
            raise UserError(self.env._("Test sample results of a submitted verification cannot be deleted."))

