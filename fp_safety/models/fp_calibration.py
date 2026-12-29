# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import UserError

DUE_SOON_DAYS = 30
ALERT_DAYS = (30, 14, 7, 1, 0)

# A calibration is evidence: a wrong one is answered with a new calibration, never an edit.
CALIBRATION_IMMUTABLE_FIELDS = {
    'equipment_id', 'calibration_date', 'result', 'certificate_ref', 'reference_standard',
    'performed_by', 'next_due_date',
}


class MaintenanceEquipment(models.Model):
    """Plant equipment (maintenance app) that needs calibration: thermometers,
    probes, scales, metal detectors, pH meters."""

    _inherit = 'maintenance.equipment'

    fp_calibration_required = fields.Boolean(
        string='Calibration required', tracking=True,
        help="Measuring or safety equipment. A reading taken with it is blocked when its calibration is not valid.")
    fp_calibration_interval = fields.Integer(
        string='Calibration interval (days)', default=365,
        help="Days between two calibrations. The next due date starts from the last passed calibration.")
    fp_plant_id = fields.Many2one('stock.warehouse', string='Plant', index='btree_not_null', check_company=True)
    fp_calibration_ids = fields.One2many('fp.calibration', 'equipment_id', string='Calibrations')
    fp_last_calibration_date = fields.Date(
        string='Last calibration', compute='_compute_fp_calibration', store=True)
    fp_next_calibration_date = fields.Date(
        string='Calibration due', compute='_compute_fp_calibration', store=True, index=True)
    fp_calibration_state = fields.Selection(
        [('not_required', 'Not required'), ('never', 'Never calibrated'), ('valid', 'Valid'),
         ('due_soon', 'Due soon'), ('overdue', 'Overdue'), ('failed', 'Failed')],
        string='Calibration status', compute='_compute_fp_calibration_state',
        search='_search_fp_calibration_state')

    @api.depends('fp_calibration_ids.result', 'fp_calibration_ids.calibration_date',
                 'fp_calibration_ids.next_due_date', 'fp_calibration_required')
    def _compute_fp_calibration(self):
        for equipment in self:
            passed = equipment.fp_calibration_ids.filtered(lambda cal: cal.result == 'pass')
            latest = max(passed, key=lambda cal: (cal.calibration_date, cal.id), default=self.env['fp.calibration'])
            equipment.fp_last_calibration_date = latest.calibration_date or False
            equipment.fp_next_calibration_date = latest.next_due_date or False

    @api.depends('fp_calibration_required', 'fp_calibration_ids.result', 'fp_calibration_ids.calibration_date',
                 'fp_next_calibration_date')
    @api.depends_context('uid')
    def _compute_fp_calibration_state(self):
        today = fields.Date.context_today(self)
        for equipment in self:
            equipment.fp_calibration_state = equipment._fp_calibration_state_on(today)

    def _fp_calibration_state_on(self, today):
        self.ensure_one()
        if not self.fp_calibration_required:
            return 'not_required'
        calibrations = self.fp_calibration_ids
        latest = max(calibrations, key=lambda cal: (cal.calibration_date, cal.id), default=None)
        if not latest:
            return 'never'
        if latest.result == 'fail':
            return 'failed'
        due = self.fp_next_calibration_date
        if not due or due < today:
            return 'overdue'
        if due <= today + timedelta(days=DUE_SOON_DAYS):
            return 'due_soon'
        return 'valid'

    def _search_fp_calibration_state(self, operator, value):
        if operator not in ('=', '!=', 'in', 'not in'):
            raise UserError(self.env._("Unsupported search on Calibration status."))
        today = fields.Date.context_today(self)
        wanted = {value} if isinstance(value, str) else set(value or [])
        candidates = self.sudo().with_context(active_test=False).search([])
        matching = candidates.filtered(lambda eq: eq._fp_calibration_state_on(today) in wanted)
        negative = operator in ('!=', 'not in')
        return [('id', 'not in' if negative else 'in', matching.ids)]

    @api.constrains('fp_calibration_interval')
    def _check_fp_calibration_interval(self):
        for equipment in self:
            if equipment.fp_calibration_required and equipment.fp_calibration_interval <= 0:
                raise UserError(self.env._("The calibration interval must be at least one day."))

    def action_fp_new_calibration(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window', 'name': self.env._("New calibration"),
            'res_model': 'fp.calibration', 'view_mode': 'form', 'target': 'current',
            'context': {'default_equipment_id': self.id},
        }

    @api.model
    def _cron_fp_calibration_alerts(self):
        """Alert on equipment whose calibration is due or lapsed: at fixed days before
        the due date, on the day, then every week while overdue."""
        today = fields.Date.context_today(self)
        equipments = self.search([('fp_calibration_required', '=', True)])
        for equipment in equipments:
            state = equipment._fp_calibration_state_on(today)
            if state == 'never':
                days_left = 0
            elif state in ('valid', 'not_required', 'failed'):
                continue
            else:
                days_left = (equipment.fp_next_calibration_date - today).days
            if days_left in ALERT_DAYS or (days_left < 0 and days_left % 7 == 0):
                if state == 'never':
                    body = self.env._("%s has never been calibrated.", equipment.display_name)
                elif days_left >= 0:
                    body = self.env._(
                        "Calibration of %(equipment)s is due in %(days)s day(s).",
                        equipment=equipment.display_name, days=days_left)
                else:
                    body = self.env._(
                        "Calibration of %(equipment)s is overdue by %(days)s day(s).",
                        equipment=equipment.display_name, days=-days_left)
                self.env['fp.alert'].notify(
                    'calibration_expiry', equipment, plant=equipment.fp_plant_id or None, body=body)


class FpCalibration(models.Model):
    """One calibration of a piece of equipment, with its certificate. A failed
    calibration puts the equipment out of calibration and opens an NCR."""

    _name = 'fp.calibration'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _description = 'Equipment Calibration'
    _order = 'calibration_date desc, id desc'
    _check_company_auto = True

    name = fields.Char(copy=False, readonly=True, default='New')
    equipment_id = fields.Many2one(
        'maintenance.equipment', string='Equipment', required=True, index=True, ondelete='restrict',
        domain="[('fp_calibration_required', '=', True)]", check_company=True)
    calibration_date = fields.Date(required=True, default=fields.Date.context_today, index=True)
    performed_by = fields.Char(string='Calibrated by', help="Internal technician or external laboratory.")
    certificate_ref = fields.Char(string='Certificate no.')
    reference_standard = fields.Char(help="Standard or reference instrument used, with its traceability.")
    result = fields.Selection([('pass', 'Passed'), ('fail', 'Failed')], required=True, default='pass', index=True)
    deviation_found = fields.Char(help="Error found against the reference, with its unit.")
    note = fields.Text()
    next_due_date = fields.Date(
        string='Next due', compute='_compute_next_due_date', store=True, readonly=False, precompute=True)
    plant_id = fields.Many2one(related='equipment_id.fp_plant_id', store=True, index='btree_not_null')
    company_id = fields.Many2one(related='equipment_id.company_id', store=True, index=True)
    hold_id = fields.Many2one('fp.hold', string='Hold', readonly=True, copy=False, ondelete='set null')
    ncr_id = fields.Many2one('fp.ncr', string='NCR', readonly=True, copy=False, ondelete='set null')

    @api.depends('calibration_date', 'result', 'equipment_id.fp_calibration_interval')
    def _compute_next_due_date(self):
        for cal in self:
            if cal.result == 'pass' and cal.calibration_date:
                interval = cal.equipment_id.fp_calibration_interval or 365
                cal.next_due_date = cal.calibration_date + timedelta(days=interval)
            else:
                cal.next_due_date = False

    @api.constrains('calibration_date')
    def _check_calibration_date(self):
        today = fields.Date.context_today(self)
        for cal in self:
            if cal.calibration_date > today:
                raise UserError(self.env._("The calibration date cannot be in the future."))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', 'New') in ('New', False):
                vals['name'] = self.env['ir.sequence'].next_by_code('fp.calibration') or 'New'
        calibrations = super().create(vals_list)
        calibrations.filtered(lambda cal: cal.result == 'fail')._fp_raise_failure()
        return calibrations

    def write(self, vals):
        if CALIBRATION_IMMUTABLE_FIELDS & set(vals) and not self.env.context.get('fp_calibration_internal'):
            raise UserError(self.env._(
                "A saved calibration cannot be changed. Add a note, or enter a new calibration to correct it."))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_logged(self):
        raise UserError(self.env._("Calibrations are records and cannot be deleted."))

    def _fp_raise_failure(self):
        """A failed calibration means the readings since the last good one are doubtful."""
        for cal in self:
            last_good = cal.equipment_id.fp_last_calibration_date
            note = self.env._(
                "%(equipment)s failed calibration %(name)s on %(date)s. Review the readings and products "
                "measured with it since the last passed calibration (%(last)s).",
                equipment=cal.equipment_id.display_name, name=cal.name, date=cal.calibration_date,
                last=last_good or self.env._("never"))
            hold = self.env['fp.hold'].create_hold(
                reason_code='calibration_failed', source_module='fp_safety', note=note,
                plant=cal.plant_id or None, target=cal)
            if hold.ncr_id:
                hold.ncr_id.sudo().write({'source_model': cal._name, 'source_res_id': cal.id})
            cal.with_context(fp_calibration_internal=True).write({'hold_id': hold.id, 'ncr_id': hold.ncr_id.id})
            self.env['fp.alert'].notify('calibration_failed', cal, plant=cal.plant_id or None, body=note)
