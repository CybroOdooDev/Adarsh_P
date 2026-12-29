# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import fields, models


class FpScheduleConfirmWizard(models.TransientModel):
    """Asks before the orders of a weekly schedule are created when some of its products cannot be made as planned."""

    _name = 'fp.schedule.confirm.wizard'
    _description = 'Confirm Orders of the Production Schedule'

    schedule_id = fields.Many2one('fp.production.schedule', required=True, readonly=True, ondelete='cascade')
    order_count = fields.Integer(readonly=True)
    skipped = fields.Text(readonly=True)
    early = fields.Text(readonly=True)
    full = fields.Text(readonly=True)

    def action_continue(self):
        self.ensure_one()
        orders, _remarks = self.schedule_id._prepare_orders()
        return self.schedule_id._create_orders(orders)
