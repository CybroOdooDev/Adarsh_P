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
from odoo.exceptions import AccessError
from odoo.tests import HttpCase, new_test_user, tagged

from odoo.addons.advanced_backend_theme.models.res_users import OS_SCHEME_COOKIE
from odoo.addons.advanced_backend_theme.tests.common import reset_theme_settings


@tagged("post_install", "-at_install")
class TestColorScheme(HttpCase):

    def setUp(self):
        super().setUp()
        reset_theme_settings(self.env)

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.user = new_test_user(cls.env, login="mbt_scheme_user", groups="base.group_user")
        cls.other = new_test_user(cls.env, login="mbt_scheme_other", groups="base.group_user")
        cls.has_enterprise_scheme = "color_scheme" in cls.env["res.users.settings"]._fields

    def _set_default(self, scheme):
        self.env["ir.config_parameter"].sudo().set_str("advanced_backend_theme.color_scheme", scheme)

    def _page(self, cookies=None):
        self.authenticate(self.user.login, self.user.login)
        return self.url_open("/odoo", cookies=cookies).text

    def test_user_can_change_only_their_own_preference(self):
        self.user.with_user(self.user).write({"mbt_color_scheme": "dark"})
        self.assertEqual(self.user.mbt_color_scheme, "dark")
        with self.assertRaises(AccessError):
            self.other.with_user(self.user).write({"mbt_color_scheme": "dark"})

    def test_company_default_is_used_until_the_user_chooses(self):
        self.assertEqual(self.user.mbt_color_scheme, "default")
        self._set_default("dark")
        self.assertEqual(self.user._mbt_effective_color_scheme(), "dark")
        self.user.mbt_color_scheme = "light"
        self.assertEqual(self.user._mbt_effective_color_scheme(), "light")

    def test_follow_the_device(self):
        self.user.mbt_color_scheme = "system"
        self.assertEqual(self.user._mbt_effective_color_scheme("dark"), "dark")
        self.assertEqual(self.user._mbt_effective_color_scheme("light"), "light")
        self.assertEqual(self.user._mbt_effective_color_scheme("purple"), "light")
        self.assertEqual(self.user._mbt_effective_color_scheme(None), "light")

    def test_page_load_applies_the_preference(self):
        html = self._page()
        self.assertRegex(html, r'<html[^>]* data-theme="light"')
        self.assertNotIn("assets_web_dark", html)

        self.user.mbt_color_scheme = "dark"
        html = self._page()
        self.assertRegex(html, r'<html[^>]* data-theme="dark"')
        dark_bundle = "web.assets_web_dark" if self.has_enterprise_scheme else "advanced_backend_theme.assets_web_dark"
        self.assertIn(f"/{dark_bundle}.min.css", html)
        # The page only reports the device's scheme when the user follows it.
        self.assertNotIn(OS_SCHEME_COOKIE, html)

    def test_page_load_follows_the_device(self):
        self.user.mbt_color_scheme = "system"
        html = self._page()
        self.assertIn(OS_SCHEME_COOKIE, html)
        self.assertRegex(html, r'<html[^>]* data-theme="light"')
        html = self._page(cookies={OS_SCHEME_COOKIE: "dark"})
        self.assertRegex(html, r'<html[^>]* data-theme="dark"')

    def test_enterprise_preference_is_kept_in_step(self):
        if not self.has_enterprise_scheme:
            self.skipTest("Odoo Enterprise's per-user colour scheme is not installed")
        settings = self.env["res.users.settings"]._find_or_create_for_user(self.user)

        self.user.mbt_color_scheme = "dark"
        self.assertEqual(settings.color_scheme, "dark")

        settings.with_user(self.user).write({"color_scheme": "light"})
        self.assertEqual(self.user.mbt_color_scheme, "light")

        # Users on "Company default" follow a change of the default.
        self.user.mbt_color_scheme = "default"
        self.env["mbt.theme"].save_settings({"color_scheme": "dark"})
        self.assertEqual(settings.color_scheme, "dark")
