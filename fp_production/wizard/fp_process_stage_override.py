# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import UserError


class FpProcessStageOverride(models.TransientModel):
    """A Food Processing Manager starts a stage that a gate rule blocks (line not cleaned, allergen changeover),
    with a reason. fp_base logs the override."""

    _name = 'fp.process.stage.override'
    _description = 'Start a Stage with Override'

    stage_id = fields.Many2one('fp.process.stage', required=True, ondelete='cascade')
    blocking = fields.Text(string='Blocked by', compute='_compute_blocking')
    reason = fields.Text(required=True)

    @api.depends('stage_id')
    def _compute_blocking(self):
        for wizard in self:
            result = self.env['fp.gate'].check('stage_start', wizard.stage_id) if wizard.stage_id else {}
            wizard.blocking = '\n'.join(f"• {f['message']}" for f in result.get('failures', [])) or False

    def action_confirm(self):
        self.ensure_one()
        if not (self.env.su or self.env.user.has_group('fp_base.group_fp_manager')):
            raise UserError(self.env._("Only a Food Processing Manager can override a stage start."))
        self.stage_id.with_context(fp_override_reason=self.reason).action_start()
        return {'type': 'ir.actions.act_window_close'}
