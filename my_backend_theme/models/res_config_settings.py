import re

from odoo import api, fields, models
from odoo.exceptions import ValidationError

PARAM_PREFIX = "my_backend_theme."
COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")

DEFAULT_PRIMARY_COLOR = "#2f5d8a"
DEFAULT_SECONDARY_COLOR = "#e07a3f"

SYSTEM_STACK = 'system-ui, -apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif'
# Selection key -> CSS font-family value. Only these values ever reach the
# stylesheet, so a font setting can never inject arbitrary CSS.
FONT_STACKS = {
    "system": SYSTEM_STACK,
    "inter": f'"Inter", {SYSTEM_STACK}',
    "roboto": f'"Roboto", {SYSTEM_STACK}',
    "open_sans": f'"Open Sans", {SYSTEM_STACK}',
    "lato": f'"Lato", {SYSTEM_STACK}',
}
FONT_SELECTION = [
    ("system", "System default"),
    ("inter", "Inter"),
    ("roboto", "Roboto"),
    ("open_sans", "Open Sans"),
    ("lato", "Lato"),
]
LAYOUT_SELECTION = [
    ("top_menu", "Top menu"),
    ("sidebar", "Sidebar"),
    ("icon_bar", "Icon bar"),
]
COLOR_SCHEME_SELECTION = [
    ("light", "Light"),
    ("dark", "Dark"),
]


def get_theme_values(env):
    """Return the saved stylesheet settings, falling back to the defaults for any
    missing or invalid value (e.g. one edited by hand in System Parameters)."""
    get_str = env["ir.config_parameter"].sudo().get_str

    def color(key, default):
        value = get_str(PARAM_PREFIX + key)
        return value.lower() if COLOR_RE.match(value) else default

    font = get_str(PARAM_PREFIX + "font_family")
    return {
        "primary_color": color("primary_color", DEFAULT_PRIMARY_COLOR),
        "secondary_color": color("secondary_color", DEFAULT_SECONDARY_COLOR),
        "font_family": font if font in FONT_STACKS else "system",
    }


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    mbt_primary_color = fields.Char(
        string="Primary Colour",
        config_parameter=PARAM_PREFIX + "primary_color",
        default=DEFAULT_PRIMARY_COLOR,
        groups="base.group_system",
    )
    mbt_secondary_color = fields.Char(
        string="Secondary Colour",
        config_parameter=PARAM_PREFIX + "secondary_color",
        default=DEFAULT_SECONDARY_COLOR,
        groups="base.group_system",
    )
    mbt_font_family = fields.Selection(
        FONT_SELECTION,
        string="Font",
        config_parameter=PARAM_PREFIX + "font_family",
        default="system",
        groups="base.group_system",
    )
    mbt_layout = fields.Selection(
        LAYOUT_SELECTION,
        string="Menu Layout",
        config_parameter=PARAM_PREFIX + "layout",
        default="top_menu",
        groups="base.group_system",
    )
    mbt_color_scheme = fields.Selection(
        COLOR_SCHEME_SELECTION,
        string="Default Colour Scheme",
        config_parameter=PARAM_PREFIX + "color_scheme",
        default="light",
        groups="base.group_system",
    )

    @api.constrains("mbt_primary_color", "mbt_secondary_color")
    def _check_mbt_colors(self):
        for settings in self:
            for field_name in ("mbt_primary_color", "mbt_secondary_color"):
                value = settings[field_name]
                if value and not COLOR_RE.match(value):
                    raise ValidationError(self.env._(
                        "%(field)s must be a hex colour such as #2f5d8a, not %(value)r.",
                        field=settings._fields[field_name].string,
                        value=value,
                    ))
