# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import fields, models


class ResUsersSettings(models.Model):
    _inherit = 'res.users.settings'

    fp_home_menu_order = fields.Json(
        string='Home menu order',
        help="XML ids of the app menus, in the order the user gave them in the home menu.",
    )
