# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from collections import Counter

from odoo import api, models


class IrUiMenu(models.Model):
    _inherit = 'ir.ui.menu'

    @api.model
    def fp_app_of_model(self, res_model):
        """ Id of the app of a page on ``res_model``, among the apps the user sees:
        the one with the most menus on that model, else with the most menus of the
        module that defines it; False if there is none. The web client asks for it when
        a page is in no menu (see theme/webclient), as users cannot read the actions.
        """
        menus = [menu for key, menu in self.load_menus(False).items() if key != 'root']
        windows = [menu for menu in menus if menu['action_model'] == 'ir.actions.act_window']
        actions = self.env['ir.actions.act_window'].sudo().browse(menu['action_id'] for menu in windows)
        action_ids = set(actions.filtered(lambda action: action.res_model == res_model).ids)
        apps = Counter(menu['app_id'] for menu in windows if menu['action_id'] in action_ids)
        module = self.env[res_model]._original_module if res_model in self.env else 'base'
        if not apps and module != 'base':  # base has models of every kind
            # hidden menus count too: those of a feature that is off still tell the app
            data = self.env['ir.model.data'].sudo().search([('module', '=', module), ('model', '=', 'ir.ui.menu')])
            roots = [int(menu.parent_path.split('/')[0]) for menu in self.sudo().browse(data.mapped('res_id')).exists()]
            visible = {menu['app_id'] for menu in menus}
            apps = Counter(root for root in roots if root in visible)
        return max(apps, key=lambda app: (apps[app], -app)) if apps else False
