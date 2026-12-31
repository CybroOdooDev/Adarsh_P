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
import base64
import io

from PIL import Image

from odoo.exceptions import ValidationError
from odoo.tests import HttpCase, tagged

from odoo.addons.advanced_backend_theme.tests.common import reset_theme_settings


def _png(color="red"):
    buffer = io.BytesIO()
    Image.new("RGB", (4, 4), color).save(buffer, format="PNG")
    # Base64 text, as the web client sends it.
    return base64.b64encode(buffer.getvalue()).decode()


SVG = base64.b64encode(b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>').decode()


@tagged("post_install", "-at_install")
class TestBranding(HttpCase):

    def setUp(self):
        super().setUp()
        reset_theme_settings(self.env)

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company

    def test_only_raster_pictures_are_accepted(self):
        for field_name in ("mbt_logo", "mbt_favicon", "mbt_login_background"):
            with self.subTest(field=field_name):
                with self.assertRaises(ValidationError):
                    self.company.write({field_name: SVG})
                self.company.write({field_name: _png()})

    def test_image_route(self):
        self.company.mbt_logo = _png()
        url = self.company._mbt_image_url("mbt_logo")
        self.assertTrue(url.startswith(f"/my_theme/image/{self.company.id}/mbt_logo?unique="))
        # Public: the login page shows it before anyone is logged in.
        response = self.url_open(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Content-Type"], "image/png")

        self.assertIsNone(self.company._mbt_image_url("mbt_favicon"))
        for path in (
            f"/my_theme/image/{self.company.id}/mbt_favicon",  # not set
            f"/my_theme/image/{self.company.id}/logo",  # not one of ours
            f"/my_theme/image/{self.company.id}/password",
            "/my_theme/image/999999/mbt_logo",  # no such company
        ):
            with self.subTest(path=path):
                self.assertEqual(self.url_open(path).status_code, 404)

    def test_login_page_shows_branding(self):
        self.company.write({"mbt_brand_name": "Northwind", "mbt_logo": _png(),
                            "mbt_login_background": _png("blue")})
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_str("advanced_backend_theme.login_style", "split")
        icp.set_str("advanced_backend_theme.login_color_scheme", "dark")
        html = self.url_open("/web/login").text
        self.assertIn('href="/my_theme/theme.css"', html)
        self.assertIn("mbt_login mbt_login_split mbt_login_scheme_dark", html)
        self.assertIn("Northwind", html)
        self.assertIn(self.company._mbt_image_url("mbt_logo"), html)
        self.assertIn(self.company._mbt_image_url("mbt_login_background"), html)

    def test_login_page_without_branding(self):
        self.company.write({"mbt_brand_name": False, "mbt_logo": False, "mbt_login_background": False})
        html = self.url_open("/web/login").text
        self.assertIn("mbt_login mbt_login_centered mbt_login_scheme_light", html)
        self.assertNotIn("mbt_login_logo", html)
        self.assertNotIn("mbt_login_picture", html)

    def test_backend_page_uses_settings_and_branding(self):
        self.company.write({"mbt_brand_name": "Northwind", "mbt_favicon": _png()})
        self.env["ir.config_parameter"].sudo().set_str("advanced_backend_theme.layout", "icon_bar")
        self.authenticate("admin", "admin")
        html = self.url_open("/odoo").text
        self.assertIn('href="/my_theme/theme.css"', html)
        self.assertIn("<title>Northwind</title>", html)
        self.assertIn(f'href="{self.company._mbt_image_url("mbt_favicon")}"', html)
        self.assertRegex(html, r'<body class="o_web_client [^"]*\bmbt_layout_icon_bar\b')

    def test_backend_page_defaults(self):
        self.company.write({"mbt_brand_name": False, "mbt_favicon": False})
        self.authenticate("admin", "admin")
        html = self.url_open("/odoo").text
        self.assertIn("<title>Odoo</title>", html)
        self.assertIn('href="/web/static/img/favicon.ico"', html)
        self.assertRegex(html, r'<body class="o_web_client mbt_theme_layout_classic mbt_layout_top_menu mbt_topbar_style_solid ')

    def test_login_page_switches(self):
        html = self.url_open("/web/login").text
        website = "website" in self.env.registry._init_modules
        if not website:  # Website replaces the login layout and its footer
            self.assertIn("Powered by <span>Odoo</span>", html)
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_str("advanced_backend_theme.hide_powered_by", "1")
        icp.set_str("advanced_backend_theme.hide_database_manager", "1")
        html = self.url_open("/web/login").text
        self.assertNotIn("Powered by <span>Odoo</span>", html)
        self.assertNotIn('href="/web/database/manager"', html)

    def test_brand_promotion(self):
        """The "Powered by Odoo" of website and portal footers."""
        def render():
            return str(self.env["ir.qweb"]._render("web.brand_promotion", {}))

        self.assertIn("o_brand_promotion", render())
        self.env["ir.config_parameter"].sudo().set_str("advanced_backend_theme.hide_powered_by", "1")
        self.assertNotIn("o_brand_promotion", render())

    def test_login_designs(self):
        icp = self.env["ir.config_parameter"].sudo()
        for style in ("glass", "panel", "minimal"):
            with self.subTest(style=style):
                icp.set_str("advanced_backend_theme.login_style", style)
                self.assertIn(f"mbt_login mbt_login_{style} ", self.url_open("/web/login").text)

    def test_login_picture_for_the_whole_page(self):
        self.company.mbt_login_background = False
        self.assertNotIn("--mbt-login-picture", self.url_open("/web/login").text)
        self.company.mbt_login_background = _png("green")
        url = self.company._mbt_image_url("mbt_login_background")
        self.assertIn(f':root {{ --mbt-login-picture: url("{url}"); }}', self.url_open("/web/login").text)
