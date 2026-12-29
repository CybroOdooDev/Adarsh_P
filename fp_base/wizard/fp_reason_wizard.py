# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import UserError


class FpReasonWizard(models.TransientModel):
    """Asks for the reason of a decision (release, reject, close) and runs it."""

    _name = 'fp.reason.wizard'
    _description = 'Decision Reason'

    action = fields.Selection([
        ('lot_release', 'Release lot'),
        ('lot_reject', 'Reject lot'),
        ('hold_release', 'Release hold'),
        ('hold_reject', 'Reject lot from hold'),
        ('ncr_close', 'Close NCR'),
        ('complaint_close', 'Close complaint'),
    ], required=True)
    res_model = fields.Char(required=True)
    res_id = fields.Integer(required=True)
    hold_decision = fields.Selection(
        [('release', 'Release the lot'), ('reject', 'Reject the lot')],
        help="What happens to the linked hold when the NCR closes.",
    )
    has_open_hold = fields.Boolean(compute='_compute_has_open_hold')
    reason = fields.Text(required=True)

    @api.depends('action', 'res_model', 'res_id')
    def _compute_has_open_hold(self):
        for wizard in self:
            record = wizard.env[wizard.res_model].browse(wizard.res_id) if wizard.res_model else False
            wizard.has_open_hold = bool(
                record and wizard.action == 'ncr_close' and record.hold_id and record.hold_id.state == 'open')

    def action_confirm(self):
        self.ensure_one()
        record = self.env[self.res_model].browse(self.res_id).exists()
        if not record:
            raise UserError(self.env._("The record no longer exists."))
        method = {
            'lot_release': lambda: record.action_fp_release(self.reason),
            'lot_reject': lambda: record.action_fp_reject(self.reason),
            'hold_release': lambda: record.action_close('release', self.reason),
            'hold_reject': lambda: record.action_close('reject', self.reason),
            'ncr_close': lambda: record.action_close(self.reason, self.hold_decision),
            'complaint_close': lambda: record.action_close(self.reason),
        }[self.action]
        method()
        return {'type': 'ir.actions.act_window_close'}
