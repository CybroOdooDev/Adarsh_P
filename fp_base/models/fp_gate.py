# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import api, models
from odoo.exceptions import UserError

from .fp_gate_check import GATE_EVENTS


class FpGate(models.AbstractModel):
    """Entry point of the readiness gate.

    ``check`` returns the result without side effects. ``enforce`` raises when a
    rule fails, unless a Food Processing Manager passes ``fp_override_reason`` in the
    context; the override is then logged.
    """

    _name = 'fp.gate'
    _description = 'Food Processing Gate'

    @api.model
    def check(self, event, record=None):
        if event not in dict(GATE_EVENTS):
            raise UserError(self.env._("Unknown gate event %s.", event))
        failures = self.env['fp.gate.check']._fp_gate_rules(event, record)
        return {
            'event': event,
            'passed': not failures,
            'failures': [{'rule': code, 'message': message} for code, message in failures],
        }

    @api.model
    def enforce(self, event, record=None):
        result = self.check(event, record)
        if result['passed']:
            return result
        messages = [failure['message'] for failure in result['failures']]
        reason = self.env.context.get('fp_override_reason')
        if reason:
            self.env['fp.override'].check_override_allowed()
            self.env['fp.override'].log(event, record, messages, reason)
            result['overridden'] = True
            return result
        raise UserError(self.env._("%(event)s is blocked:\n%(rules)s", event=event, rules='\n'.join(messages)))
