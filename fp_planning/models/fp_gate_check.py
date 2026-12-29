# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
import pytz

from odoo import api, fields, models


class FpGateCheck(models.AbstractModel):
    """Contract: fp.gate.check. Blocks production stage start if the active
    confirmed crew has any worker who has not cleared today's Pre-work Check."""

    _inherit = 'fp.gate.check'

    @api.model
    def _fp_resolve_shift_and_date(self, stage):
        """Prefer the MO's selected Work Shift; otherwise fall back to the current clock shift (user tz)."""
        Shift = self.env['fp.work.shift'].sudo()
        mo_shift = stage.order_id.fp_work_shift_id
        if mo_shift:
            return mo_shift, fields.Date.context_today(self)
        tz = pytz.timezone(self.env.user.tz or 'UTC')
        return Shift._fp_current(tz=tz)

    @api.model
    def _fp_gate_rules(self, event, record):
        failures = super()._fp_gate_rules(event, record)
        if event != 'stage_start' or not record or record._name != 'fp.process.stage':
            return failures
        if 'fp.prework.check' not in self.env or not record.workcenter_id:
            return failures
        shift, today = self._fp_resolve_shift_and_date(record)
        if not shift:
            return failures
        assignment = self.env['fp.line.assignment'].sudo().search([
            ('line_id', '=', record.workcenter_id.id),
            ('date', '=', today),
            ('shift_id', '=', shift.id),
            ('company_id', '=', record.company_id.id),
            ('state', '=', 'confirmed'),
        ], limit=1)
        if not assignment:
            return failures
        not_ready = assignment.crew_ids.filtered(
            lambda m: m.hygiene_status in ('not_cleared', 'missed', 'draft')
        )
        if not_ready:
            labels = dict(self.env['fp.line.assignment.line']._fields['hygiene_status'].selection)
            details = ', '.join(
                f"{m.employee_id.name} ({labels.get(m.hygiene_status, m.hygiene_status)})"
                for m in not_ready
            )
            failures.append(('crew_hygiene_not_cleared', self.env._(
                "Cannot start stage %(stage)s: crew members have not cleared today's "
                "Pre-work Check: %(details)s.",
                stage=record.display_name,
                details=details,
            )))
        return failures

