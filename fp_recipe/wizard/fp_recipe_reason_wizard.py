# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import fields, models
from odoo.exceptions import UserError


class FpRecipeReasonWizard(models.TransientModel):
    """Asks for a mandatory reason when obsoleting, failing a trial, or approving/rejecting a substitute."""

    _name = 'fp.recipe.reason.wizard'
    _description = 'Recipe Decision Reason'

    action = fields.Selection([
        ('version_obsolete', 'Mark Version Obsolete'),
        ('trial_fail', 'Mark Trial Failed'),
        ('substitute_approve', 'QA Approve Substitute'),
        ('substitute_reject', 'Reject Substitute'),
        ('shelf_life_reject', 'Reject Shelf-Life Study'),
    ], required=True)
    res_model = fields.Char(required=True)
    res_id = fields.Integer(required=True)
    reason = fields.Text(required=True, string='Reason')

    def action_confirm(self):
        self.ensure_one()
        record = self.env[self.res_model].browse(self.res_id).exists()
        if not record:
            raise UserError(self.env._("The record no longer exists."))
        actions = {
            'version_obsolete': lambda: record.action_set_obsolete(self.reason),
            'trial_fail': lambda: record.action_fail_trial(self.reason),
            'substitute_approve': lambda: record.action_approve(self.reason),
            'substitute_reject': lambda: record.action_reject(self.reason),
            'shelf_life_reject': lambda: record.action_reject(self.reason),
        }
        result = actions[self.action]()
        if isinstance(result, dict):
            return result
        return {'type': 'ir.actions.act_window_close'}
