# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models


class FpShelfLifeFinishWizard(models.TransientModel):
    """Finish testing today, or cancel and go on testing on the planned days."""

    _name = 'fp.shelf.life.finish.wizard'
    _description = 'Finish Shelf-Life Testing'

    study_id = fields.Many2one('fp.shelf.life.study', required=True, readonly=True, ondelete='cascade')
    finish_date = fields.Date(compute='_compute_untested')
    target_days = fields.Integer(related='study_id.target_days')
    recommended_days = fields.Integer(related='study_id.recommended_days', string='Shelf Life (days)')
    next_test_date = fields.Date(related='study_id.next_test_date')
    has_failed = fields.Boolean(related='study_id.has_failed')
    untested_days = fields.Char(compute='_compute_untested', string='Days Not Tested')
    same_day_only = fields.Boolean(compute='_compute_untested')

    @api.depends('study_id')
    def _compute_untested(self):
        for wizard in self:
            test_days = wizard.study_id.test_day_ids.sorted('day')
            untested = test_days.filtered(lambda d: d.state == 'pending')
            wizard.finish_date = fields.Date.context_today(wizard)
            wizard.untested_days = ', '.join(str(day) for day in untested.mapped('day'))
            wizard.same_day_only = test_days.filtered(lambda d: d.state == 'pass').mapped('day') == [0]

    def action_confirm(self):
        self.ensure_one()
        self.study_id.action_complete()
        return {'type': 'ir.actions.act_window_close'}
