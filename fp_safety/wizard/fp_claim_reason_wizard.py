# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import fields, models
from odoo.exceptions import UserError


class FpClaimReasonWizard(models.TransientModel):
    """Asks for the reason of a claim decision and runs it. The reason is kept in the approval history."""

    _name = 'fp.claim.reason.wizard'
    _description = 'Claim Decision Reason'

    action = fields.Selection([
        ('reject', 'Reject claim'),
        ('suspend', 'Suspend claim'),
        ('withdraw', 'Withdraw claim'),
        ('revise', 'Revise claim'),
    ], required=True)
    claim_id = fields.Many2one('fp.product.claim', required=True, ondelete='cascade')
    reason = fields.Text(required=True)

    def action_confirm(self):
        self.ensure_one()
        claim = self.claim_id.exists()
        if not claim:
            raise UserError(self.env._("The claim no longer exists."))
        {
            'reject': claim.action_reject,
            'suspend': claim.action_suspend,
            'withdraw': claim.action_withdraw,
            'revise': claim.action_revise,
        }[self.action](self.reason)
        return {'type': 'ir.actions.act_window_close'}
