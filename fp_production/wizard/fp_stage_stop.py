# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models


class FpStageStop(models.TransientModel):
    """Stop a running stage with a blocking reason (Odoo's work-center loss reasons)."""

    _name = 'fp.stage.stop'
    _description = 'Stop a Process Stage'

    stage_id = fields.Many2one('fp.process.stage', required=True, ondelete='cascade')
    stage_workcenter_id = fields.Many2one(related='stage_id.workcenter_id')
    workcenter_id = fields.Many2one(
        'mrp.workcenter', string='Production line',
        help="The stage has no production line yet: the stop is recorded on this one.")
    loss_id = fields.Many2one(
        'mrp.workcenter.productivity.loss', string='Reason', required=True,
        domain="[('manual', '=', True), ('loss_type', 'in', ('availability', 'quality'))]")
    description = fields.Text(string='Details')

    @api.depends('stage_id')
    def _compute_display_name(self):
        for wizard in self:
            wizard.display_name = wizard.stage_id.display_name

    def action_confirm(self):
        self.ensure_one()
        self.stage_id._fp_stop(self.loss_id, self.description, workcenter=self.workcenter_id)
        return {'type': 'ir.actions.act_window_close'}
