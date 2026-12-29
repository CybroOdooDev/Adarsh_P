# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import UserError


class FpHold(models.Model):
    """A red tag on a lot, batch or order: is it safe to use right now?

    Several holds can stack on one lot; the lot is released only when all of
    them are closed. Holds are created by other modules through ``create_hold``.
    """

    _name = 'fp.hold'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'fp.audit.mixin']
    _description = 'Hold'
    _order = 'id desc'
    _check_company_auto = True
    _fp_audit_fields = ('reason_id', 'release_rule', 'release_date')
    _fp_audit_state_field = 'state'

    name = fields.Char(required=True, copy=False, readonly=True, default='New')
    state = fields.Selection([('open', 'Open'), ('closed', 'Closed')], default='open', required=True,
                             readonly=True, tracking=True, index=True)
    lot_id = fields.Many2one('stock.lot', string='Lot', index='btree_not_null', ondelete='cascade',
                             check_company=True)
    product_id = fields.Many2one(related='lot_id.product_id', store=True, index=True)
    target_model = fields.Char(string='Other target model', help="Batch or order held instead of a lot.")
    target_res_id = fields.Many2oneReference(string='Other target', model_field='target_model')
    target_name = fields.Char()
    reason_id = fields.Many2one('fp.hold.reason', string='Reason', required=True, tracking=True)
    reason_note = fields.Text(string='Details')
    source_module = fields.Char(required=True, default='fp_base', help="Module that raised the hold.")
    release_rule = fields.Selection(
        [('manual', 'QA decision'), ('date', 'Release date')], default='manual', required=True, tracking=True,
    )
    release_date = fields.Datetime()
    ncr_id = fields.Many2one('fp.ncr', string='NCR', copy=False, ondelete='set null')
    plant_id = fields.Many2one('stock.warehouse', string='Plant', index='btree_not_null')
    company_id = fields.Many2one('res.company', required=True, index=True, default=lambda self: self.env.company)
    closed_by = fields.Many2one('res.users', readonly=True)
    closed_date = fields.Datetime(readonly=True)
    close_decision = fields.Selection([('release', 'Released'), ('reject', 'Rejected')], readonly=True)
    close_reason = fields.Text(readonly=True)

    @api.constrains('lot_id', 'target_model', 'target_res_id')
    def _check_target(self):
        for hold in self:
            if not hold.lot_id and not (hold.target_model and hold.target_res_id):
                raise UserError(self.env._("A hold needs a lot or another target."))

    @api.constrains('release_rule', 'release_date')
    def _check_release_date(self):
        for hold in self:
            if hold.release_rule == 'date' and not hold.release_date:
                raise UserError(self.env._("A hold released by date needs a release date."))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', 'New') == 'New':
                vals['name'] = self.env['ir.sequence'].next_by_code('fp.hold') or 'New'
        holds = super().create(vals_list)
        for hold in holds:
            hold._fp_after_raise()
        return holds

    def _fp_after_raise(self):
        """Every hold, from the form or from another module, gets its NCR (when the
        reason asks for one) and alerts the people holding the matching role."""
        self.ensure_one()
        if self.reason_id.creates_ncr and not self.ncr_id:
            self.ncr_id = self.env['fp.ncr'].sudo().create({
                'description': self.reason_note or self.reason_id.name,
                'source': self.source_module,
                'lot_id': self.lot_id.id,
                'hold_id': self.id,
                'severity': 'major',
                'plant_id': self.plant_id.id,
                'company_id': self.company_id.id,
            })
        if self.reason_id.creates_capa and self.ncr_id and not self.ncr_id.sudo().capa_ids:
            self.ncr_id.sudo()._fp_create_capa()
        self.env['fp.alert'].notify('lot_on_hold', self, plant=self.plant_id or None)

    @api.model
    def create_hold(self, lot=None, reason_code='manual', source_module='fp_base', note=None,
                    release_date=None, plant=None, target=None):
        """Contract entry point for other modules.

        :param lot: ``stock.lot`` to hold (optional when ``target`` is given)
        :param reason_code: code of an ``fp.hold.reason`` record
        :param release_date: datetime; makes the hold release itself at that time
        :param target: another record (batch, order) held instead of a lot
        :return: the new hold, with an NCR when the reason asks for one
        """
        reason = self.env['fp.hold.reason'].search([('code', '=', reason_code)], limit=1)
        if not reason:
            raise UserError(self.env._("Unknown hold reason code %s.", reason_code))
        values = {
            'reason_id': reason.id,
            'reason_note': note,
            'source_module': source_module,
            'plant_id': plant.id if plant else False,
            'release_rule': 'date' if release_date else reason.release_rule,
            'release_date': release_date or False,
        }
        if lot:
            values['lot_id'] = lot.id
            values['company_id'] = lot.company_id.id or self.env.company.id
        if target:
            values.update(target_model=target._name, target_res_id=target.id, target_name=target.display_name)
        hold = self.sudo().create(values)
        return hold.with_env(self.env)

    def action_close(self, decision='release', reason=None):
        """Close the hold. A Food Processing Manager decides (area roles
        from other modules, such as QA Manager, imply it); a release
        date closes by itself through the scheduled job."""
        if not (self.env.su or self.env.user.has_group('fp_base.group_fp_manager')):
            raise UserError(self.env._("Only a Food Processing Manager can close a hold."))
        if decision not in ('release', 'reject'):
            raise UserError(self.env._("Decision must be release or reject."))
        if not reason:
            raise UserError(self.env._("A reason is required to close a hold."))
        for hold in self.filtered(lambda h: h.state == 'open'):
            hold.with_context(fp_reason=reason).write({
                'state': 'closed',
                'closed_by': self.env.user.id,
                'closed_date': fields.Datetime.now(),
                'close_decision': decision,
                'close_reason': reason,
            })
            if decision == 'reject' and hold.lot_id:
                hold.lot_id.with_context(fp_reason=reason).fp_qa_state = 'rejected'
        return True

    @api.model
    def _cron_release_due_holds(self):
        due = self.search([
            ('state', '=', 'open'), ('release_rule', '=', 'date'), ('release_date', '<=', fields.Datetime.now()),
        ])
        due.sudo().action_close('release', self.env._("Release date reached."))
