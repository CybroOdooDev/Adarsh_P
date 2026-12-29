# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import UserError

ALERT_DAYS = (14, 7, 1, 0)


class FpComplianceItem(models.Model):
    """Something that expires and must be renewed: a licence, a certificate, a
    third-party audit, a pest-control contract, a medical fitness certificate.
    The renewal calendar shows them all by expiry date."""

    _name = 'fp.compliance.item'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'fp.audit.mixin']
    _description = 'Compliance Item'
    _order = 'expiry_date, id'
    _check_company_auto = True
    _fp_audit_fields = ('name', 'item_type', 'reference_number', 'issue_date', 'expiry_date', 'plant_id',
                        'responsible_id')
    _fp_audit_state_field = 'state'

    name = fields.Char(string='Title', required=True, tracking=True)
    item_type = fields.Selection(
        [('licence', 'Licence or registration'), ('certificate', 'Certification'), ('audit', 'Audit'),
         ('contract', 'Service contract'), ('medical', 'Medical fitness'), ('training', 'Training'),
         ('insurance', 'Insurance'), ('other', 'Other')],
        string='Type', required=True, default='certificate', tracking=True)
    authority = fields.Char(string='Issued by', help="Authority, certification body or supplier.")
    reference_number = fields.Char(string='Number')
    plant_id = fields.Many2one('stock.warehouse', string='Plant', index='btree_not_null', check_company=True)
    responsible_id = fields.Many2one('res.users', string='Responsible', default=lambda self: self.env.user, tracking=True)
    issue_date = fields.Date()
    expiry_date = fields.Date(string='Expires on', required=True, index=True, tracking=True)
    reminder_days = fields.Integer(string='Remind before (days)', default=30, required=True)
    reminder_date = fields.Date(compute='_compute_reminder_date', store=True, index=True)
    state = fields.Selection(
        [('active', 'Active'), ('renewed', 'Renewed'), ('cancelled', 'Cancelled')],
        default='active', required=True, readonly=True, copy=False, tracking=True, index=True)
    expiry_state = fields.Selection(
        [('valid', 'Valid'), ('due', 'Renewal due'), ('expired', 'Expired'), ('closed', 'Closed')],
        compute='_compute_expiry_state', search='_search_expiry_state')
    days_left = fields.Integer(compute='_compute_expiry_state')
    previous_id = fields.Many2one('fp.compliance.item', string='Renews', readonly=True, copy=False, ondelete='set null')
    renewed_by_id = fields.Many2one('fp.compliance.item', string='Renewed by', readonly=True, copy=False, ondelete='set null')
    note = fields.Text()
    company_id = fields.Many2one('res.company', required=True, index=True, default=lambda self: self.env.company)
    active = fields.Boolean(default=True)

    @api.constrains('issue_date', 'expiry_date', 'reminder_days')
    def _check_dates(self):
        for item in self:
            if item.issue_date and item.issue_date > item.expiry_date:
                raise UserError(self.env._("%s expires before it was issued.", item.name))
            if item.reminder_days < 0:
                raise UserError(self.env._("Remind before (days) cannot be negative."))

    @api.depends('expiry_date', 'reminder_days')
    def _compute_reminder_date(self):
        for item in self:
            item.reminder_date = item.expiry_date - timedelta(days=item.reminder_days) if item.expiry_date else False

    @api.depends('expiry_date', 'reminder_date', 'state')
    @api.depends_context('uid')
    def _compute_expiry_state(self):
        today = fields.Date.context_today(self)
        for item in self:
            item.days_left = (item.expiry_date - today).days if item.expiry_date else 0
            item.expiry_state = item._fp_expiry_state_on(today)

    def _fp_expiry_state_on(self, today):
        self.ensure_one()
        if self.state != 'active':
            return 'closed'
        if self.expiry_date < today:
            return 'expired'
        if self.reminder_date <= today:
            return 'due'
        return 'valid'

    def _search_expiry_state(self, operator, value):
        if operator not in ('=', '!=', 'in', 'not in'):
            raise UserError(self.env._("Unsupported search on Expiry status."))
        today = fields.Date.context_today(self)
        wanted = {value} if isinstance(value, str) else set(value or [])
        items = self.sudo().with_context(active_test=False).search([])
        matching = items.filtered(lambda item: item._fp_expiry_state_on(today) in wanted)
        return [('id', 'not in' if operator in ('!=', 'not in') else 'in', matching.ids)]

    def write(self, vals):
        if self.filtered(lambda item: item.state != 'active') and {'expiry_date', 'issue_date', 'item_type'} & set(vals):
            raise UserError(self.env._("A renewed or cancelled item cannot be changed. Edit its renewal instead."))
        return super().write(vals)

    @api.model_create_multi
    def create(self, vals_list):
        items = super().create(vals_list)
        for item in items.filtered('previous_id'):
            previous = item.previous_id
            if previous.state == 'active':
                previous.with_context(fp_reason=self.env._("Renewed by %s.", item.display_name)).write({
                    'state': 'renewed', 'renewed_by_id': item.id})
        return items

    def action_renew(self):
        """Open the renewal: a new item that carries the details, dated from the end of this one.
        The old item is marked renewed when the new one is saved."""
        self.ensure_one()
        if self.state != 'active':
            raise UserError(self.env._("Only an active item can be renewed."))
        start = max(self.expiry_date, fields.Date.context_today(self)) if self.expiry_date else fields.Date.context_today(self)
        span = (self.expiry_date - self.issue_date).days if self.issue_date else 365
        return {
            'type': 'ir.actions.act_window', 'name': self.env._("Renew %s", self.name),
            'res_model': self._name, 'view_mode': 'form', 'target': 'current',
            'context': {
                'default_previous_id': self.id, 'default_name': self.name, 'default_item_type': self.item_type,
                'default_authority': self.authority, 'default_plant_id': self.plant_id.id,
                'default_responsible_id': self.responsible_id.id, 'default_reminder_days': self.reminder_days,
                'default_issue_date': start, 'default_expiry_date': start + timedelta(days=span or 365),
            },
        }

    def action_cancel(self):
        for item in self:
            if item.state != 'active':
                raise UserError(self.env._("Only an active item can be cancelled."))
        self.write({'state': 'cancelled'})
        return True

    @api.model
    def _cron_fp_expiry_alerts(self):
        """Alert at the start of the reminder window, then at fixed days before expiry, on the day,
        and every week once expired."""
        today = fields.Date.context_today(self)
        for item in self.search([('state', '=', 'active'), ('reminder_date', '<=', today)]):
            days_left = (item.expiry_date - today).days
            if days_left == item.reminder_days or days_left in ALERT_DAYS or (days_left < 0 and days_left % 7 == 0):
                if days_left >= 0:
                    body = self.env._(
                        "%(item)s expires in %(days)s day(s), on %(date)s.",
                        item=item.display_name, days=days_left, date=item.expiry_date)
                else:
                    body = self.env._(
                        "%(item)s expired %(days)s day(s) ago, on %(date)s.",
                        item=item.display_name, days=-days_left, date=item.expiry_date)
                self.env['fp.alert'].notify('certificate_expiry', item, plant=item.plant_id or None, body=body)
                if item.responsible_id and days_left in (item.reminder_days, 0):
                    item.activity_schedule(
                        'mail.mail_activity_data_todo', summary=self.env._("Renew %s", item.name),
                        note=body, user_id=item.responsible_id.id, date_deadline=item.expiry_date)
