from odoo.tests import HttpCase, tagged

from odoo.addons.my_backend_theme.models.res_config_settings import (
    DEFAULT_PRIMARY_COLOR,
    DEFAULT_SECONDARY_COLOR,
    FONT_STACKS,
)

URL = "/my_theme/theme.css"


@tagged("post_install", "-at_install")
class TestThemeCss(HttpCase):

    def _set(self, **values):
        icp = self.env["ir.config_parameter"].sudo()
        for key, value in values.items():
            icp.set_str(f"my_backend_theme.{key}", value)

    def test_defaults_served_without_login(self):
        response = self.url_open(URL)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Content-Type"], "text/css; charset=utf-8")
        self.assertIn(f"--mbt-primary: {DEFAULT_PRIMARY_COLOR};", response.text)
        self.assertIn(f"--mbt-secondary: {DEFAULT_SECONDARY_COLOR};", response.text)
        self.assertIn(f"--mbt-font-family: {FONT_STACKS['system']};", response.text)

    def test_saved_settings_reach_the_stylesheet(self):
        self._set(primary_color="#123456", secondary_color="#654321", font_family="lato")
        css = self.url_open(URL).text
        self.assertIn("--mbt-primary: #123456;", css)
        self.assertIn("--mbt-secondary: #654321;", css)
        self.assertIn(f"--mbt-font-family: {FONT_STACKS['lato']};", css)

    def test_invalid_parameters_never_reach_the_stylesheet(self):
        self._set(primary_color="red;}body{display:none", font_family="x;}*{color:red")
        css = self.url_open(URL).text
        self.assertNotIn("display:none", css)
        self.assertNotIn("color:red", css)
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

    def test_backend_page_links_the_stylesheet(self):
        self.authenticate("admin", "admin")
        response = self.url_open("/odoo")
        self.assertEqual(response.status_code, 200)
        self.assertIn(f'href="{URL}"', response.text)
