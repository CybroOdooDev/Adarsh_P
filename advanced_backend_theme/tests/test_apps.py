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

from odoo.addons.advanced_backend_theme.models.theme import chrome_color, get_theme_values
from odoo.addons.advanced_backend_theme.tests.common import reset_theme_settings


def _picture(size, fmt="PNG", color="red"):
    buffer = io.BytesIO()
    Image.new("RGB", size, color).save(buffer, format=fmt)
    return base64.b64encode(buffer.getvalue()).decode()


@tagged("post_install", "-at_install")
class TestApps(HttpCase):
    """Installed app (PWA), customer portal and Point of Sale colours."""

    def setUp(self):
        super().setUp()
        reset_theme_settings(self.env)
        self.icp = self.env["ir.config_parameter"].sudo()
        self.icp.set_str("web.web_app_name", None)
        self.company = self.env.company
        self.company.write({"mbt_brand_name": False, "mbt_app_icon": False})

    def _set(self, **values):
        self.env["mbt.theme"].save_settings(values)

    def _manifest(self):
        response = self.url_open("/web/manifest.webmanifest")
        self.assertEqual(response.status_code, 200)
        return response.json()

    # ---- Title bar colour ---------------------------------------------------

    def test_chrome_color(self):
        values = get_theme_values(self.env)
        self.assertEqual(chrome_color(values), values["primary_color"])
        # Dark: a deep tint of the (lighter) dark primary, like --mbt-chrome.
        dark = chrome_color(values, dark=True)
        self.assertRegex(dark, r"^#[0-9a-f]{6}$")
        self.assertNotEqual(dark, values["primary_color"])
        self.assertEqual(chrome_color({**values, "topbar_style": "light"}), "#ffffff")
        self.assertEqual(chrome_color({**values, "topbar_style": "glass"}, dark=True), "#1a1c22")
        self.assertIsNone(chrome_color({**values, "pwa_colors": False}))

    # ---- Manifest -------------------------------------------------------------

    def test_manifest_follows_the_theme(self):
        self._set(primary_color="#123456", color_preset="custom")
        manifest = self._manifest()
        self.assertEqual(manifest["theme_color"], "#123456")
        self.assertEqual(manifest["background_color"], "#123456")
        self.assertEqual(manifest["name"], "Odoo")
        self.assertTrue(manifest["icons"][0]["src"].startswith("/web/static/img/"))

        self._set(pwa_colors=False)
        self.assertEqual(self._manifest()["theme_color"], "#714B67")

    def test_manifest_name(self):
        self.company.mbt_brand_name = "Acme Desk"
        # Public request: the manifest is fetched for the main company.
        self.assertEqual(self._manifest()["name"], "Acme Desk")
        self.icp.set_str("web.web_app_name", "Acme App")
        self.assertEqual(self._manifest()["name"], "Acme App")

    def test_app_icon(self):
        with self.assertRaises(ValidationError):  # too small
            self.company.mbt_app_icon = _picture((64, 64))
        with self.assertRaises(ValidationError):  # GIF is not resized
            self.company.mbt_app_icon = _picture((256, 256), "GIF")
        # Not square: centred on a square.
        self.company.mbt_app_icon = _picture((400, 256))

        icons = self._manifest()["icons"]
        self.assertEqual([icon["sizes"] for icon in icons], ["192x192", "512x512"])
        for icon in icons:
            response = self.url_open(icon["src"])
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers["Content-Type"], "image/png")
            self.assertIn("immutable", response.headers["Cache-Control"])
            image = Image.open(io.BytesIO(response.content))
            size = int(icon["sizes"].split("x")[0])
            self.assertEqual(image.size, (size, size))
            self.assertEqual(image.getpixel((0, 0))[3], 0)  # transparent padding

        # iPhone and iPad: white padding, iOS shows transparency as black.
        response = self.url_open(self.company._mbt_app_icon_url(180))
        image = Image.open(io.BytesIO(response.content)).convert("RGBA")
        self.assertEqual(image.size, (180, 180))
        self.assertEqual(image.getpixel((0, 0)), (255, 255, 255, 255))

        for path in (
            f"/my_theme/app_icon/{self.company.id}/64",  # not a served size
            "/my_theme/app_icon/999999/192",  # no such company
        ):
            with self.subTest(path=path):
                self.assertEqual(self.url_open(path).status_code, 404)

    def test_backend_page(self):
        self._set(primary_color="#123456", color_preset="custom")
        self.company.mbt_app_icon = _picture((512, 512))
        # The light top bar colour; the admin may have chosen dark mode.
        self.env.ref("base.user_admin").mbt_color_scheme = "light"
        self.authenticate("admin", "admin")
        html = self.url_open("/odoo").text
        self.assertIn('<meta name="theme-color" content="#123456"/>', html)
        self.assertIn(f'<link rel="apple-touch-icon" href="/my_theme/app_icon/{self.company.id}/180?unique=', html)

        self._set(pwa_colors=False)
        self.company.mbt_app_icon = False
        html = self.url_open("/odoo").text
        self.assertIn('<meta name="theme-color" content="#71639e"/>', html)
        self.assertIn('<link rel="apple-touch-icon" href="/web/static/img/odoo-icon-ios.png"/>', html)

    # ---- Portal and Point of Sale ---------------------------------------------

    def test_portal_colors(self):
        if self.env["ir.module.module"]._get("website").state == "installed":
            self.skipTest("With the Website app, portal pages use the website theme.")
        # /web/login is on the frontend layout, like portal pages.
        self.assertNotIn("mbt_portal_colors", self.url_open("/web/login").text)
        self._set(portal_colors=True)
        html = self.url_open("/web/login").text
        self.assertRegex(html, r'id="wrapwrap" class="[^"]*\bmbt_portal_colors\b')

    def test_pos_css_in_session_info(self):
        self.authenticate("admin", "admin")
        self.assertNotIn("css", self.make_jsonrpc_request("/web/session/get_session_info")["mbt_theme"])
        self._set(pos_colors=True, primary_color="#123456", color_preset="custom")
        theme = self.make_jsonrpc_request("/web/session/get_session_info")["mbt_theme"]
        self.assertIn("--mbt-primary: #123456;", theme["css"])

    def test_pos_bundle(self):
        if self.env["ir.module.module"]._get("point_of_sale").state != "installed":
            self.skipTest("Point of Sale is not installed.")
        bundle = self.env["ir.qweb"]._get_asset_bundle("point_of_sale.assets_prod")
        self.assertIn("mbt_pos_theme_css", bundle.js().raw.decode())
        self.assertIn(".mbt_pos_colors", bundle.css().raw.decode())

    def test_pos_colors_in_the_pos(self):
        if self.env["ir.module.module"]._get("point_of_sale").state != "installed":
            self.skipTest("Point of Sale is not installed.")
        if not self.company.chart_template:
            self.skipTest("A Point of Sale needs a chart of accounts.")
        if self.env["ir.module.module"]._get("pos_settle_due").state == "installed":
            # Its JavaScript fails to load with the Community code it was
            # tested against, which stops the whole Point of Sale.
            self.skipTest("pos_settle_due (Enterprise) breaks the Point of Sale page here.")
        config = self.env["pos.config"].create({"name": "Theme test"})
        self._set(pos_colors=True, primary_color="#123456", color_preset="custom")
        self.browser_js(
            f"/pos/ui/{config.id}",
            code="""
                if (!document.body.classList.contains("mbt_pos_colors")) {
                    throw new Error(`No mbt_pos_colors: ${document.body.className} ${!!odoo.__session_info__?.mbt_theme}`);
                }
                const button = document.createElement("button");
                button.className = "btn btn-primary";
                document.body.append(button);
                const color = getComputedStyle(button).backgroundColor;
                if (color !== "rgb(18, 52, 86)") {
                    throw new Error(`POS primary button: ${color}`);
                }
                console.log("test successful");
            """,
            ready="document.readyState === 'complete'",
            login="admin",
        )
