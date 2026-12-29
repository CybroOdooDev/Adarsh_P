# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import fields, models


class ResUsers(models.Model):
    _inherit = 'res.users'

    fp_all_plants = fields.Boolean(
        string='All plants', default=True,
        help="The user sees holds and NCRs of every plant. Untick to restrict the user to the plants below.",
    )
    fp_plant_ids = fields.Many2many(
        'stock.warehouse', 'fp_user_plant_rel', 'user_id', 'warehouse_id', string='Plants',
    )
    fp_muted_event_ids = fields.Many2many(
        'fp.alert.event', 'fp_user_muted_event_rel', 'user_id', 'event_id', string='Muted alerts',
        help="Non-critical alerts this user does not want. Critical alerts are always sent.",
    )
