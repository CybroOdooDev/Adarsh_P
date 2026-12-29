# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import UserError


class FpComplaint(models.Model):
    """Customer complaint: who complained, about which lot, and what was done about it.

    Raising a complaint opens an NCR and, when asked, holds the lot. Investigation,
    root cause, CAPA and trends are added by fp_quality; the customer portal of
    fp_traceability creates complaints through this model.
    """

    _name = 'fp.complaint'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'fp.audit.mixin']
    _description = 'Customer Complaint'
    _order = 'id desc'
    _check_company_auto = True
    _fp_audit_fields = ('partner_id', 'lot_id', 'severity', 'hold_id', 'ncr_id')
    _fp_audit_state_field = 'state'

    name = fields.Char(required=True, copy=False, readonly=True, default='New')
    state = fields.Selection(
        [('new', 'New'), ('investigating', 'Investigating'), ('closed', 'Closed')],
        default='new', required=True, readonly=True, copy=False, tracking=True, index=True,
    )
    partner_id = fields.Many2one('res.partner', string='Customer', required=True, index=True, tracking=True)
    lot_id = fields.Many2one('stock.lot', string='Lot', index='btree_not_null', check_company=True, tracking=True)
    product_id = fields.Many2one(related='lot_id.product_id', store=True, index=True)
    description = fields.Text(required=True)
    received_date = fields.Date(default=fields.Date.context_today, required=True)
    channel = fields.Selection(
        [('phone', 'Phone'), ('email', 'Email'), ('portal', 'Portal'), ('visit', 'Visit'), ('other', 'Other')],
        default='phone', required=True,
    )
    severity = fields.Selection(
        [('minor', 'Minor'), ('major', 'Major'), ('critical', 'Critical')],
        default='minor', required=True, tracking=True,
    )
    hold_lot = fields.Boolean(
        string='Hold the lot', copy=False,
        help="Put the lot on hold while the complaint is investigated. Needs a lot.",
    )
    hold_id = fields.Many2one('fp.hold', string='Hold', readonly=True, copy=False, ondelete='set null')
    ncr_id = fields.Many2one('fp.ncr', string='NCR', readonly=True, copy=False, ondelete='set null')
    plant_id = fields.Many2one('stock.warehouse', string='Plant', index='btree_not_null')
    company_id = fields.Many2one('res.company', required=True, index=True, default=lambda self: self.env.company)
    close_reason = fields.Text(readonly=True)
    closed_by = fields.Many2one('res.users', readonly=True)
    closed_date = fields.Datetime(readonly=True)

    @api.constrains('hold_lot', 'lot_id')
    def _check_hold_needs_lot(self):
        for complaint in self:
            if complaint.hold_lot and not complaint.lot_id:
                raise UserError(self.env._("Choose the lot before holding it."))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', 'New') == 'New':
                vals['name'] = self.env['ir.sequence'].next_by_code('fp.complaint') or 'New'
        complaints = super().create(vals_list)
        for complaint in complaints:
            complaint._fp_raise_ncr()
        return complaints

    def _fp_raise_ncr(self):
        """Open the NCR, with a hold on the lot when the complaint asks for it."""
        self.ensure_one()
        note = self.env._("Customer complaint %(name)s from %(customer)s: %(text)s",
                          name=self.name, customer=self.partner_id.display_name, text=self.description)
        if self.hold_lot and self.lot_id:
            hold = self.env['fp.hold'].create_hold(
                lot=self.lot_id, reason_code='complaint', source_module='fp_base',
                note=note, plant=self.plant_id or None)
            ncr = hold.ncr_id
        else:
            hold = self.env['fp.hold']
            ncr = self.env['fp.ncr'].sudo().create({
                'description': note, 'source': 'fp_base', 'lot_id': self.lot_id.id,
                'severity': self.severity, 'plant_id': self.plant_id.id, 'company_id': self.company_id.id,
            })
        if ncr:
            ncr.sudo().write({
                'source': 'complaint', 'source_model': self._name, 'source_res_id': self.id,
                'severity': self.severity})
        self.with_context(fp_audit_skip=True).write({'hold_id': hold.id, 'ncr_id': ncr.id})

    def action_investigate(self):
        for complaint in self.filtered(lambda c: c.state == 'new'):
            complaint.state = 'investigating'
        return True

    def action_close(self, reason=None):
        if not (self.env.su or self.env.user.has_group('fp_base.group_fp_manager')):
            raise UserError(self.env._("Only a Food Processing Manager can close a complaint."))
        if not reason:
            raise UserError(self.env._("A reason is required to close a complaint."))
        for complaint in self.filtered(lambda c: c.state != 'closed'):
            if complaint.ncr_id and complaint.ncr_id.state != 'closed':
                raise UserError(self.env._(
                    "Close NCR %s before closing the complaint.", complaint.ncr_id.name))
            complaint.with_context(fp_reason=reason).write({
                'state': 'closed', 'close_reason': reason,
                'closed_by': self.env.user.id, 'closed_date': fields.Datetime.now()})
        return True
