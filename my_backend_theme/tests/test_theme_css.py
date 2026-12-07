from odoo.tests import HttpCase, tagged

from odoo.addons.my_backend_theme.models.theme import (
    DEFAULT_PRIMARY_COLOR,
    DEFAULT_SECONDARY_COLOR,
    SYSTEM_STACK,
)
from odoo.addons.my_backend_theme.tests.common import reset_theme_settings

URL = "/my_theme/theme.css"


@tagged("post_install", "-at_install")
class TestThemeCss(HttpCase):

    def setUp(self):
        super().setUp()
        reset_theme_settings(self.env)

    def _set(self, **values):
        icp = self.env["ir.config_parameter"].sudo()
        for key, value in values.items():
            icp.set_str(f"my_backend_theme.{key}", value)

    def _root_block(self, css):
        return css.split(":root {", 1)[1].split("}", 1)[0]

    def _dark_block(self, css):
        return css.split('html[data-theme="dark"] {', 1)[1].split("}", 1)[0]

    def test_defaults_served_without_login(self):
        response = self.url_open(URL)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Content-Type"], "text/css; charset=utf-8")
        root = self._root_block(response.text)
        self.assertIn(f"--mbt-primary: {DEFAULT_PRIMARY_COLOR};", root)
        self.assertIn(f"--mbt-secondary: {DEFAULT_SECONDARY_COLOR};", root)
        self.assertIn(f"--mbt-font-family: {SYSTEM_STACK};", root)
        self.assertIn("--mbt-font-scale: 100%;", root)
        self.assertNotIn("@import", response.text)

    def test_saved_settings_reach_the_stylesheet(self):
        self._set(primary_color="#123456", secondary_color="#654321",
                  font_family="lato", font_size="large")
        css = self.url_open(URL).text
        root = self._root_block(css)
        self.assertIn("--mbt-primary: #123456;", root)
        self.assertIn("--mbt-primary-rgb: 18, 52, 86;", root)
        self.assertIn("--mbt-secondary: #654321;", root)
        self.assertIn(f'--mbt-font-family: "Lato", {SYSTEM_STACK};', root)
        self.assertIn("--mbt-font-scale: 106.25%;", root)
        # Lato ships with Odoo: no request to Google.
        self.assertNotIn("@import", css)

    def test_google_font_is_imported(self):
        self._set(font_family="inter")
        css = self.url_open(URL).text
        self.assertTrue(css.startswith(
            '@import url("https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap");',
        ))
        self.assertIn(f'--mbt-font-family: "Inter", {SYSTEM_STACK};', css)

    def test_text_colour_contrasts_with_background(self):
        self._set(primary_color="#f5f5f5", secondary_color="#1a1a1a")
        root = self._root_block(self.url_open(URL).text)
        self.assertIn("--mbt-on-primary: #111827;", root)
        self.assertIn("--mbt-on-secondary: #ffffff;", root)

    def test_dark_scheme_gets_lighter_accents(self):
        self._set(primary_color="#000000", secondary_color="#000000")
        dark = self._dark_block(self.url_open(URL).text)
        # 25% and 20% of the way to white.
        self.assertIn("--mbt-primary: #404040;", dark)
        self.assertIn("--mbt-secondary: #333333;", dark)

    def test_invalid_parameters_never_reach_the_stylesheet(self):
        self._set(primary_color="red;}body{display:none", font_family="x;}*{color:red",
                  font_size="1000%")
        css = self.url_open(URL).text
        self.assertNotIn("display:none", css)
        self.assertNotIn("color:red", css)
        self.assertNotIn("1000%", css)
        self.assertIn(f"--mbt-primary: {DEFAULT_PRIMARY_COLOR};", css)

    def test_etag_allows_not_modified(self):
        first = self.url_open(URL)
        etag = first.headers["ETag"]
        self.assertEqual(first.headers["Cache-Control"], "no-cache")
        again = self.url_open(URL, headers={"If-None-Match": etag})
        self.assertEqual(again.status_code, 304)
        self._set(primary_color="#000001")
        changed = self.url_open(URL, headers={"If-None-Match": etag})
        self.assertEqual(changed.status_code, 200)
