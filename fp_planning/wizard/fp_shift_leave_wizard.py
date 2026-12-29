# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import fields, models
from odoo.exceptions import ValidationError


class FpShiftLeaveWizard(models.TransientModel):
    _name = 'fp.shift.leave.wizard'
    _description = 'Mark Shift Leave Wizard'

    roster_ids = fields.Many2many(
        'fp.shift.roster',
        'fp_shift_leave_wiz_roster_rel',
        'wizard_id',
        'roster_id',
        string='Shifts',
        required=True,
    )
    reason = fields.Text(
        required=True,
        help="Reason for marking this shift as Leave (e.g. Sick leave, Weekly off, Personal).",
    )

    def action_confirm_leave(self):
        self.ensure_one()
        reason = (self.reason or '').strip()
        if not reason:
            raise ValidationError(self.env._("Please enter a reason before marking Leave."))
        self.roster_ids.write({
            'state': 'leave',
            'leave_reason': reason,
        })
        for rec in self.roster_ids:
            rec.message_post(body=self.env._("Marked as Leave. Reason: %s", reason))
        return {'type': 'ir.actions.act_window_close'}

