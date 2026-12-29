# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from dateutil.relativedelta import relativedelta

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError


class FpAuditProgramme(models.Model):
    """A recurring audit. The daily scheduler creates each audit some days before its date."""

    _name = 'fp.audit.programme'
    _inherit = ['mail.thread', 'fp.audit.scope.mixin', 'fp.audit.mixin']
    _description = 'Audit Programme'
    _order = 'next_date, id'
    _check_company_auto = True
    _fp_audit_fields = ('interval_number', 'interval_type', 'next_date', 'active')

    name = fields.Char(string='Programme', required=True, tracking=True)
    interval_number = fields.Integer(string='Repeat every', default=3, required=True)
    interval_type = fields.Selection(
        [('weeks', 'Weeks'), ('months', 'Months'), ('years', 'Years')], default='months', required=True)
    next_date = fields.Date(string='Next audit', required=True, index=True, tracking=True,
                            default=fields.Date.context_today)
    lead_days = fields.Integer(
        string='Create before (days)', default=30, required=True,
        help="The audit is created this many days before its date, so that it can be prepared.")
    audit_ids = fields.One2many('fp.audit', 'programme_id', string='Audits')
    audit_count = fields.Integer(compute='_compute_audit_count')
    active = fields.Boolean(default=True)

    @api.constrains('interval_number', 'lead_days')
    def _check_interval(self):
        for programme in self:
            if programme.interval_number < 1:
                raise ValidationError(self.env._("Repeat every must be at least 1."))
            if programme.lead_days < 0:
                raise ValidationError(self.env._("Create before (days) cannot be negative."))

    @api.depends('audit_ids')
    def _compute_audit_count(self):
        for programme in self:
            programme.audit_count = len(programme.audit_ids)

    def _fp_has_open_audit(self):
        self.ensure_one()
        return bool(self.sudo().audit_ids.filtered(lambda audit: audit.state in ('planned', 'in_progress')))

    def _fp_create_audit(self):
        """Create the next audit and move the programme on to the date after it."""
        self.ensure_one()
        today = fields.Date.context_today(self)
        values = self._convert_to_write({fname: self[fname] for fname in self._fp_scope_fields()})
        audit = self.env['fp.audit'].create({
            **values, 'programme_id': self.id, 'planned_date': max(self.next_date, today)})
        step = relativedelta(**{self.interval_type: self.interval_number})
        next_date = self.next_date + step
        while next_date <= today:
            next_date += step
        self.next_date = next_date
        return audit

    def action_create_audit(self):
        """Create the next audit now, without waiting for the scheduler."""
        self.ensure_one()
        if self._fp_has_open_audit():
            raise UserError(self.env._("This programme already has an open audit. Complete or cancel it first."))
        audit = self._fp_create_audit()
        return {'type': 'ir.actions.act_window', 'res_model': 'fp.audit', 'res_id': audit.id, 'view_mode': 'form'}

    def action_view_audits(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window', 'name': self.env._("Audits"), 'res_model': 'fp.audit',
            'view_mode': 'list,form', 'domain': [('programme_id', '=', self.id)],
        }

    @api.model
    def _cron_fp_plan_audits(self):
        """Daily: create the audits that fall due. A programme never has two open audits."""
        today = fields.Date.context_today(self)
        for programme in self.search([]):
            if programme.next_date - relativedelta(days=programme.lead_days) > today or programme._fp_has_open_audit():
                continue
            audit = programme._fp_create_audit()
            self.env['fp.alert'].notify(
                'audit_due', audit, plant=audit.plant_id or None,
                body=self.env._("%(audit)s (%(programme)s) is planned for %(date)s.",
                                audit=audit.name, programme=programme.name, date=audit.planned_date))
