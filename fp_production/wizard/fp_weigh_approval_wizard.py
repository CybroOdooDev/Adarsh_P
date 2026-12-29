# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import fields, models


class FpWeighApprovalWizard(models.TransientModel):
    _name = 'fp.weigh.approval.wizard'
    _description = 'Weigh-Up Supervisor Approval'

    line_id = fields.Many2one(
        'fp.weigh.line', string='Weigh-Up Line', required=True, readonly=True,
        help="Out-of-tolerance weigh-up line awaiting a supervisor decision.")
    product_id = fields.Many2one(related='line_id.product_id', readonly=True)
    lot_id = fields.Many2one(related='line_id.lot_id', readonly=True)
    uom_id = fields.Many2one(related='line_id.uom_id', readonly=True)
    target_qty = fields.Float(related='line_id.target_qty', readonly=True)
    min_qty = fields.Float(related='line_id.min_qty', readonly=True)
    max_qty = fields.Float(related='line_id.max_qty', readonly=True)
    actual_qty = fields.Float(related='line_id.actual_qty', readonly=True)
    variance_qty = fields.Float(related='line_id.variance_qty', readonly=True)
    variance_pct = fields.Float(related='line_id.variance_pct', readonly=True)
    decision = fields.Selection(
        [('approve', 'Approve & Accept'), ('reject', 'Reject & Re-weigh')],
        required=True, default='approve',
        help="Approve & Accept to accept the weighed quantity with an audit override, or Reject & Re-weigh to require a fresh re-weigh.")
    reason = fields.Text(
        string='Reason', required=True,
        help="Mandatory justification recorded on the weigh-up line and audit override log.")

    def action_confirm(self):
        self.ensure_one()
        if self.decision == 'approve':
            self.line_id.action_approve(self.reason)
            return {'type': 'ir.actions.act_window_close'}
        new_lines = self.line_id.action_reject(self.reason)
        if len(new_lines) == 1:
            return {
                'type': 'ir.actions.act_window',
                'name': self.env._("Re-weigh Line"),
                'res_model': 'fp.weigh.line',
                'view_mode': 'form',
                'res_id': new_lines.id,
                'target': 'current',
            }
        return {'type': 'ir.actions.act_window_close'}
