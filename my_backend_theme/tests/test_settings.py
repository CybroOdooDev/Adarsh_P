from odoo.exceptions import AccessError, ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.my_backend_theme.models.res_config_settings import (
    DEFAULT_PRIMARY_COLOR,
    DEFAULT_SECONDARY_COLOR,
    get_theme_values,
)


@tagged("post_install", "-at_install")
class TestThemeSettings(TransactionCase):

    def _param(self, key):
        return self.env["ir.config_parameter"].sudo().get_str(f"my_backend_theme.{key}")

    def test_save_stores_every_setting_as_config_parameter(self):
        self.env["res.config.settings"].create({
            "mbt_primary_color": "#112233",
            "mbt_secondary_color": "#AABBCC",
            "mbt_font_family": "roboto",
            "mbt_layout": "sidebar",
            "mbt_color_scheme": "dark",
        }).execute()
        self.assertEqual(self._param("primary_color"), "#112233")
        self.assertEqual(self._param("secondary_color"), "#AABBCC")
        self.assertEqual(self._param("font_family"), "roboto")
        self.assertEqual(self._param("layout"), "sidebar")
        self.assertEqual(self._param("color_scheme"), "dark")

        settings = self.env["res.config.settings"].create({})
        self.assertEqual(settings.mbt_primary_color, "#112233")
        self.assertEqual(settings.mbt_layout, "sidebar")
        self.assertEqual(settings.mbt_color_scheme, "dark")

    def test_invalid_colour_is_rejected(self):
        for bad in ("#12", "red", "#11223g", "#112233; } body { display: none"):
            with self.subTest(value=bad), self.assertRaises(ValidationError):
                self.env["res.config.settings"].create({"mbt_primary_color": bad})
        with self.assertRaises(ValidationError):
            self.env["res.config.settings"].create({"mbt_secondary_color": "blue"})

    def test_settings_restricted_to_administrators(self):
        for groups in ("base.group_user", "base.group_erp_manager"):
            user = new_test_user(self.env, login=f"mbt_{groups.split('.')[1]}", groups=groups)
            with self.subTest(groups=groups), self.assertRaises(AccessError):
                self.env["res.config.settings"].with_user(user).create({
                    "mbt_primary_color": "#000000",
                })

    def test_theme_values_fall_back_on_bad_parameters(self):
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_str("my_backend_theme.primary_color", "url(javascript:alert(1))")
        icp.set_str("my_backend_theme.secondary_color", "#ABCDEF")
        icp.set_str("my_backend_theme.font_family", "Comic Sans; }")
        self.assertEqual(get_theme_values(self.env), {
            "primary_color": DEFAULT_PRIMARY_COLOR,
            "secondary_color": "#abcdef",
            "font_family": "system",
        })
        icp.set_str("my_backend_theme.secondary_color", None)
        self.assertEqual(get_theme_values(self.env)["secondary_color"], DEFAULT_SECONDARY_COLOR)
