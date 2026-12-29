# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import models


class HrLeave(models.Model):
    """Sync approved Time Off requests one-way into Shift Planning (hr.leave -> fp.shift.roster)."""

    _inherit = 'hr.leave'

    def _fp_leave_reason_text(self):
        self.ensure_one()
        leave_type = self.holiday_status_id.name or self.env._('Time Off')
        desc = (self.name or '').strip()
        return f"{leave_type}: {desc}" if desc else leave_type

    def _fp_sync_roster_leave(self):
        """Mark overlapping Shift Planning entries as Leave when Time Off is approved."""
        Roster = self.env['fp.shift.roster'].sudo()
        for leave in self:
            if leave.state != 'validate' or not leave.employee_id:
                continue
            date_from = leave.request_date_from
            date_to = leave.request_date_to or date_from
            if not date_from:
                continue
            entries = Roster.search([
                ('employee_id', '=', leave.employee_id.id),
                ('date', '>=', date_from),
                ('date', '<=', date_to),
                ('state', '!=', 'leave'),
            ])
            if entries:
                reason = leave._fp_leave_reason_text()
                entries.write({
                    'state': 'leave',
                    'leave_reason': reason,
                    'hr_leave_id': leave.id,
                })
                for entry in entries:
                    entry.message_post(body=self.env._(
                        "Automatically marked as Leave from approved Time Off (%s).",
                        reason,
                    ))

    def _fp_revert_roster_leave(self):
        """Reset linked Shift Planning entries back to Draft when Time Off is refused/cancelled."""
        Roster = self.env['fp.shift.roster'].sudo()
        for leave in self:
            entries = Roster.search([
                ('hr_leave_id', '=', leave.id),
                ('state', '=', 'leave'),
            ])
            if entries:
                entries.write({
                    'state': 'draft',
                    'leave_reason': False,
                    'hr_leave_id': False,
                })
                for entry in entries:
                    entry.message_post(body=self.env._(
                        "Reset to Draft because the linked Time Off request was refused or cancelled."
                    ))

    def write(self, vals):
        res = super().write(vals)
        if 'state' in vals:
            new_state = vals['state']
            if new_state == 'validate':
                self._fp_sync_roster_leave()
            elif new_state in ('refuse', 'cancel', 'draft', 'confirm'):
                self._fp_revert_roster_leave()
        return res

