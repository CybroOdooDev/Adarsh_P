#############################################################################
#
#    Cybrosys Technologies Pvt. Ltd.
#
#    Copyright (C) 2026-TODAY Cybrosys Technologies(<https://www.cybrosys.com>)
#    Author: Cybrosys Techno Solutions (odoo@cybrosys.com)
#
#    You can modify it under the terms of the GNU LESSER
#    GENERAL PUBLIC LICENSE (LGPL v3), Version 3.
#
#    This program is distributed in the hope that it will be useful,
#    but WITHOUT ANY WARRANTY; without even the implied warranty of
#    MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#    GNU LESSER GENERAL PUBLIC LICENSE (LGPL v3) for more details.
#
#    You should have received a copy of the GNU LESSER GENERAL PUBLIC LICENSE
#    (LGPL v3) along with this program.
#    If not, see <https://www.gnu.org/licenses/>.
#
#############################################################################
from odoo.tests import HttpCase, tagged

from odoo.addons.advanced_backend_theme.models.theme import get_theme_values
from odoo.addons.advanced_backend_theme.tests.common import reset_theme_settings


@tagged("post_install", "-at_install")
class TestUi(HttpCase):

    def test_sidebar_dashboard_and_dark_toggle(self):
        reset_theme_settings(self.env)
        self.env["ir.config_parameter"].sudo().set_str("advanced_backend_theme.layout", "sidebar")
        admin = self.env.ref("base.user_admin")
        admin.mbt_color_scheme = "light"
        self.start_tour("/odoo", "advanced_backend_theme_tour", login="admin")
        self.assertEqual(admin.mbt_color_scheme, "dark")

    def test_theme_settings_drawer(self):
        reset_theme_settings(self.env)
        self.env.ref("base.user_admin").mbt_color_scheme = "light"
        self.start_tour("/odoo", "advanced_backend_theme_settings_tour", login="admin")
        values = get_theme_values(self.env)
        self.assertEqual(values["layout"], "top_menu")  # the preview was cancelled
        self.assertEqual(values["color_preset"], "forest")
        self.assertEqual(values["primary_color"], "#2e6b4f")

    def test_record_preview_and_chatter_beside(self):
        reset_theme_settings(self.env)
        self.env["mbt.theme"].save_settings({"chatter_position": "side", "record_preview": True})
        self.env["res.partner"].create({"name": "MBT Preview Partner"})
        action = self.env.ref("base.action_partner_form")
        self.start_tour(f"/odoo/action-{action.id}?view_type=list", "advanced_backend_theme_features_tour",
                        login="admin")

    def test_line_search(self):
        reset_theme_settings(self.env)
        model = self.env["ir.model"]._get("res.partner")
        self.start_tour(f"/odoo/action-base.action_model_model/{model.id}",
                        "advanced_backend_theme_line_search_tour", login="admin")

    def test_topbar_menus(self):
        reset_theme_settings(self.env)
        self.env["mbt.theme"].save_settings({"hide_help_link": True})
        self.env["res.lang"]._activate_lang("fr_FR")
        admin = self.env.ref("base.user_admin")
        admin.lang = "en_US"
        contacts = self.env.ref("base.action_partner_form")
        self.env["mbt.bookmark"].search([("user_id", "=", admin.id)]).unlink()
        self.env["mbt.bookmark"].create({"name": "Contacts", "url": f"/odoo/action-{contacts.id}",
                                         "user_id": admin.id})
        models = self.env.ref("base.action_model_model")
        self.start_tour(f"/odoo/action-{models.id}", "advanced_backend_theme_topbar_tour", login="admin")
        bookmarks = self.env["mbt.bookmark"].search([("user_id", "=", admin.id)])
        self.assertEqual(bookmarks.mapped("name"), ["Model list"])
        self.assertTrue(bookmarks.url.startswith(f"/odoo/action-{models.id}"))
        self.assertEqual(admin.lang, "fr_FR")

    def test_icon_panel_only_with_menus(self):
        """Icons + panel: no empty panel for an app without menus (Dashboard);
        the page starts right after the icons. Settings has menus: panel shown."""
        reset_theme_settings(self.env)
        self.env["ir.config_parameter"].sudo().set_str("advanced_backend_theme.layout", "icon_panel")
        self.env.ref("base.user_admin").mbt_color_scheme = "light"
        check = """
            (async () => {
                const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
                await wait(500);
                const panel = document.querySelector(".mbt_app_panel");
                const rail = document.querySelector(".mbt_app_sidebar");
                const content = document.querySelector(".o_action_manager");
                const gap = content.getBoundingClientRect().left - rail.getBoundingClientRect().right;
                const expectPanel = %s;
                if (!!panel !== expectPanel) {
                    console.error(`panel shown: ${!!panel}, expected: ${expectPanel}`);
                } else if (!expectPanel && gap > 40) {
                    console.error(`${gap}px of empty space between the icons and the page`);
                } else if (expectPanel && content.getBoundingClientRect().left < panel.getBoundingClientRect().right) {
                    console.error("the page is under the panel");
                } else {
                    console.log("test successful");
                }
            })();
        """
        ready = "!!document.querySelector('.mbt_app_sidebar') && !!document.querySelector('.o_action_manager .o_action')"
        self.browser_js("/odoo/action-advanced_backend_theme.action_dashboard", check % "false", ready=ready, login="admin")
        self.browser_js("/odoo/action-base.action_res_users", check % "true", ready=ready, login="admin")
