# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import api, models

GATE_EVENTS = [
    ('stage_start', 'Production stage start'),
    ('stage_complete', 'Production stage complete'),
    ('ccp_entry', 'CCP reading entry'),
    ('qc_entry', 'QC result entry'),
    ('receipt_validate', 'Receipt validation'),
    ('putaway', 'Putaway'),
    ('sign_off', 'Sign-off'),
    ('dispatch', 'Dispatch'),
    ('label_check', 'Label check'),
]


class FpGateCheck(models.AbstractModel):
    """Rule registry. A module adds readiness rules by inheriting this model
    and extending ``_fp_gate_rules``; modules never call each other.

    .. code-block:: python

        class MyGateCheck(models.AbstractModel):
            _inherit = 'fp.gate.check'

            @api.model
            def _fp_gate_rules(self, event, record):
                failures = super()._fp_gate_rules(event, record)
                if event == 'stage_start' and not record.line_clean:
                    failures.append(('line_clean', self.env._("The line is not cleaned.")))
                return failures
    """

    _name = 'fp.gate.check'
    _description = 'Food Processing Gate Rules'

    @api.model
    def _fp_gate_rules(self, event, record):
        """Return a list of (rule code, message) for every failed rule."""
        failures = []
        if event == 'sign_off':
            if not self.env.context.get('fp_reason'):
                failures.append(('sign_off_reason', self.env._("A reason is required to sign off.")))
            if not self.env.user.has_group('fp_base.group_fp_user'):
                failures.append(('sign_off_role', self.env._("Only Food Processing users can sign off.")))
        return failures
