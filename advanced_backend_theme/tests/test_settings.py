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
import importlib.util
import io

from PIL import Image

from odoo.exceptions import AccessError, ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged
from odoo.tools import file_path

from odoo.addons.advanced_backend_theme.models.theme import (
    COLOR_PRESETS,
    DEFAULT_PRIMARY_COLOR,
    SETTINGS,
    body_classes,
    default_theme_values,
    get_theme_values,
)
from odoo.addons.advanced_backend_theme.tests.common import reset_theme_settings

NEW_VALUES = {
    "color_preset": "custom",
    "primary_color": "#112233",
    "secondary_color": "#AABBCC",
    "dark_primary_color": "#445566",
    "font_family": "roboto",
    "custom_font": "Lexend Deca",
    "font_size": "large",
    "theme_layout": "banner",
    "layout": "sidebar",
    "topbar_style": "glass",
    "tab_style": "pills",
    "button_style": "soft",
    "field_style": "filled",
    "checkbox_style": "round",
    "popup_animation": "zoom",
    "color_scheme": "dark",
    "login_style": "split",
    "login_color_scheme": "auto",
    "chatter_position": "bottom",
    "line_search": False,
    "record_preview": True,
    "print_preview": True,
    "bookmarks": False,
    "language_switcher": False,
    "hide_powered_by": True,
    "hide_database_manager": True,
    "hide_help_link": True,
    "hide_odoo_account": True,
    "hide_upgrade_prompts": True,
    "pwa_colors": False,
    "portal_colors": True,
    "pos_colors": True,
    "copilot": True,
    "copilot_model": "claude-sonnet-5-5",
}


def _png(color="red"):
    buffer = io.BytesIO()
    Image.new("RGB", (4, 4), color).save(buffer, format="PNG")
    return base64.b64encode(buffer.getvalue()).decode()


@tagged("post_install", "-at_install")
class TestThemeSettings(TransactionCase):

    def setUp(self):
        super().setUp()
        reset_theme_settings(self.env)
        self.Theme = self.env["mbt.theme"]

    def _param(self, key):
        return self.env["ir.config_parameter"].sudo().get_str(f"advanced_backend_theme.{key}")

    def test_every_setting_is_covered(self):
        self.assertEqual(set(NEW_VALUES), set(SETTINGS))

    def test_get_settings(self):
        settings = self.Theme.get_settings()
        self.assertEqual(settings["values"], default_theme_values())
        self.assertEqual(settings["defaults"], default_theme_values())
        self.assertEqual([p["key"] for p in settings["presets"]], list(COLOR_PRESETS))
        self.assertIn({"key": "inter", "label": "Inter", "family": "Inter", "google": True}, settings["fonts"])
        self.assertEqual(settings["branding"]["company_name"], self.env.company.name)

    def test_save_stores_every_setting(self):
        result = self.Theme.save_settings(NEW_VALUES)
        expected = {**NEW_VALUES, "secondary_color": "#aabbcc"}
        self.assertEqual(result["values"], expected)
        self.assertEqual(get_theme_values(self.env), expected)
        self.assertEqual(self._param("layout"), "sidebar")
        # Saving the default for an optional value removes the parameter.
        self.Theme.save_settings({"dark_primary_color": "", "custom_font": ""})
        self.assertFalse(self._param("dark_primary_color"))
        self.assertEqual(get_theme_values(self.env)["custom_font"], "")

    def test_save_partial(self):
        self.Theme.save_settings({"layout": "icon_bar"})
        values = get_theme_values(self.env)
        self.assertEqual(values["layout"], "icon_bar")
        self.assertEqual(values["primary_color"], DEFAULT_PRIMARY_COLOR)

    def test_invalid_values_are_rejected(self):
        for values in (
            {"primary_color": "red"},
            {"primary_color": "#112233; } body { display: none"},
            {"dark_primary_color": "#12"},
            {"layout": "nope"},
            {"font_family": ["inter"]},
            {"custom_font": 'Inter"); } * { color: red'},
            {"custom_font": "Inter  Tight"},
            {"unknown": "x"},
        ):
            with self.subTest(values=values), self.assertRaises(ValidationError):
                self.Theme.save_settings(values)
        with self.assertRaises(ValidationError):
            self.Theme.save_settings(["layout"])
        self.assertEqual(get_theme_values(self.env), default_theme_values())

    def test_preview_css_does_not_save(self):
        css = self.Theme.preview_css({"primary_color": "#123456", "custom_font": "Lexend"})
        self.assertIn("--mbt-primary: #123456;", css)
        self.assertIn("family=Lexend:wght", css)
        self.assertIn('--mbt-font-family: "Lexend",', css)
        self.assertEqual(get_theme_values(self.env)["primary_color"], DEFAULT_PRIMARY_COLOR)
        with self.assertRaises(ValidationError):
            self.Theme.preview_css({"primary_color": "url(x)"})

    def test_dark_primary_colour(self):
        css = self.Theme.preview_css({"primary_color": "#000000", "dark_primary_color": "#abcdef"})
        dark = css.split('html[data-theme="dark"] {', 1)[1]
        self.assertIn("--mbt-primary: #abcdef;", dark)

    def test_branding(self):
        result = self.Theme.save_settings({}, {"brand_name": "  Northwind ", "logo": _png()})
        company = self.env.company
        self.assertEqual(company.mbt_brand_name, "Northwind")
        self.assertTrue(company.mbt_logo)
        self.assertEqual(result["branding"]["logo_url"], company._mbt_image_url("mbt_logo"))
        # None keeps a picture, False removes it.
        self.Theme.save_settings({}, {"logo": None, "favicon": _png("blue")})
        self.assertTrue(company.mbt_logo)
        self.assertTrue(company.mbt_favicon)
        self.Theme.save_settings({}, {"logo": False, "brand_name": ""})
        self.assertFalse(company.mbt_logo)
        self.assertFalse(company.mbt_brand_name)
        for branding in ({"logo": "not base64!"}, {"password": "x"},
                         {"logo": base64.b64encode(b"<svg/>").decode()}):
            with self.subTest(branding=branding), self.assertRaises(ValidationError):
                self.Theme.save_settings({}, branding)

    def test_restricted_to_administrators(self):
        for groups in ("base.group_user", "base.group_erp_manager"):
            user = new_test_user(self.env, login=f"mbt_{groups.split('.')[1]}", groups=groups)
            Theme = self.Theme.with_user(user)
            for method, args in (("get_settings", ()), ("preview_css", ({},)),
                                 ("save_settings", ({"layout": "sidebar"},))):
                with self.subTest(groups=groups, method=method), self.assertRaises(AccessError):
                    getattr(Theme, method)(*args)
        self.assertEqual(get_theme_values(self.env)["layout"], "top_menu")

    def test_theme_values_fall_back_on_bad_parameters(self):
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_str("advanced_backend_theme.primary_color", "url(javascript:alert(1))")
        icp.set_str("advanced_backend_theme.secondary_color", "#ABCDEF")
        icp.set_str("advanced_backend_theme.custom_font", "x;}")
        for key in ("font_family", "font_size", "layout", "theme_layout", "topbar_style", "tab_style",
                    "button_style", "field_style", "checkbox_style", "popup_animation", "color_scheme",
                    "login_style", "login_color_scheme", "color_preset"):
            icp.set_str(f"advanced_backend_theme.{key}", "nope; }")
        self.assertEqual(get_theme_values(self.env), {
            **default_theme_values(),
            "secondary_color": "#abcdef",
        })

    def test_body_classes(self):
        defaults = (
            "mbt_theme_layout_classic mbt_layout_top_menu mbt_topbar_style_solid mbt_tab_style_default"
            " mbt_button_style_default mbt_field_style_default mbt_checkbox_style_default"
            " mbt_popup_animation_default mbt_chatter_position_auto"
        )
        self.assertEqual(body_classes(default_theme_values()), defaults)
        classes = body_classes({**default_theme_values(), "theme_layout": "workspace", "layout": "icon_panel",
                                "topbar_style": "light", "button_style": "pill",
                                "chatter_position": "bottom"}).split()
        for cls in ("mbt_theme_layout_workspace", "mbt_layout_icon_panel", "mbt_topbar_style_light",
                    "mbt_button_style_pill", "mbt_chatter_position_bottom"):
            self.assertIn(cls, classes)

    def test_body_classes_of_switches(self):
        """A switch that is on adds ``mbt_<key>``; one that is off adds nothing."""
        on = {key: True for key in ("hide_powered_by", "hide_help_link", "hide_odoo_account", "hide_upgrade_prompts")}
        classes = body_classes({**default_theme_values(), **on}).split()
        for key in on:
            self.assertIn(f"mbt_{key}", classes)
        self.assertNotIn("mbt_hide", body_classes(default_theme_values()))
        # Switches without a body class stay out of it.
        classes = body_classes({**default_theme_values(), "hide_database_manager": True, "bookmarks": True})
        self.assertNotIn("database", classes)
        self.assertNotIn("bookmarks", classes)

    def test_switches(self):
        """On/off settings are stored as 1/0 and read back as booleans."""
        self.Theme.save_settings({"line_search": False, "record_preview": True})
        params = self.env["ir.config_parameter"].sudo()
        self.assertEqual(params.get_str("advanced_backend_theme.line_search"), "0")
        self.assertEqual(params.get_str("advanced_backend_theme.record_preview"), "1")
        values = get_theme_values(self.env)
        self.assertIs(values["line_search"], False)
        self.assertIs(values["record_preview"], True)
        self.assertIs(values["print_preview"], False)  # default
        with self.assertRaises(ValidationError):
            self.Theme.save_settings({"print_preview": "maybe"})
        with self.assertRaises(ValidationError):
            self.Theme.save_settings({"chatter_position": "left"})


@tagged("post_install", "-at_install")
class TestLayoutMigration(TransactionCase):

    def test_removed_layouts_are_renamed(self):
        path = file_path("advanced_backend_theme/migrations/20.0.3.5.0/post-migrate.py")
        spec = importlib.util.spec_from_file_location("mbt_post_migrate_20_0_3_5_0", path)
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        icp = self.env["ir.config_parameter"].sudo()
        for old, new in (("cards", "workspace"), ("contrast", "classic"), ("banner", "banner")):
            with self.subTest(old=old):
                icp.set_str("advanced_backend_theme.theme_layout", old)
                self.env.flush_all()  # the SQL below must see the value
                migration.migrate(self.env.cr, "20.0.3.4.0")
                self.env.invalidate_all()
                self.env.transaction.invalidate_ormcache('stable')  # system parameters are cached
                self.assertEqual(icp.get_str("advanced_backend_theme.theme_layout"), new)
