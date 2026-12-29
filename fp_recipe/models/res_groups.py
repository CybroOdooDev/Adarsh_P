# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import api, models


class ResGroups(models.Model):
    _inherit = 'res.groups'

    @api.ondelete(at_uninstall=False)
    def _unlink_except_settings_group(self):
        """Not checked while this module is uninstalled, because the override belongs to it.

        Otherwise Odoo keeps the groups of its settings: the features stay switched on for every user, and are
        still on when the module is installed again.
        """
        return super()._unlink_except_settings_group()
