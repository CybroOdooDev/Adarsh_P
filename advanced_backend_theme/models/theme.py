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
"""Theme settings: what can be set, how it is stored and checked, and the
stylesheet built from it.

Every setting is a global ``ir.config_parameter`` named ``advanced_backend_theme.<key>``.
Branding (brand name, logo, pictures) is per company, see res_company.py.
The browser edits the settings in the theme drawer through ``mbt.theme``.
"""
import base64
import binascii
import os
import re
from urllib.parse import quote_plus

from odoo import api, models
from odoo.exceptions import AccessError, ValidationError

PARAM_PREFIX = "advanced_backend_theme."
COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
# A Google Fonts family name: letters, digits and single spaces.
FONT_NAME_RE = re.compile(r"^[A-Za-z0-9]+( [A-Za-z0-9]+){0,5}$")

DEFAULT_PRIMARY_COLOR = "#2f5d8a"
DEFAULT_SECONDARY_COLOR = "#e07a3f"

# Preset key -> (label, primary, secondary)
COLOR_PRESETS = {
    "harbour": ("Harbour", DEFAULT_PRIMARY_COLOR, DEFAULT_SECONDARY_COLOR),
    "cobalt": ("Cobalt", "#1d5fd6", "#22b8cf"),
    "lagoon": ("Lagoon", "#0e7c86", "#f2a541"),
    "forest": ("Forest", "#2e6b4f", "#d9a441"),
    "jade": ("Jade", "#108a62", "#5b6cff"),
    "olive": ("Olive", "#5d6b2f", "#c9773b"),
    "plum": ("Plum", "#6b3f7a", "#3fa7a0"),
    "amethyst": ("Amethyst", "#7048c8", "#f0628a"),
    "mulberry": ("Mulberry", "#9b2b6a", "#f2b33d"),
    "ruby": ("Ruby", "#b3263e", "#2b7a9e"),
    "cherry": ("Cherry", "#d6334f", "#3a3f58"),
    "terracotta": ("Terracotta", "#b4532a", "#2f6f8f"),
    "saffron": ("Saffron", "#c27a0e", "#2c5d63"),
    "slate": ("Slate", "#475569", "#0ea5e9"),
    "graphite": ("Graphite", "#3b4a5a", "#e05d5d"),
    "midnight": ("Midnight", "#1e2a4a", "#f5b942"),
}

SYSTEM_STACK = 'system-ui, -apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif'
# Key -> (label, CSS family name or None for the system stack, source)
#   local: files shipped by Odoo in web/static/fonts (see static/src/scss/fonts.scss)
#   google: loaded from fonts.googleapis.com
FONTS = {
    "system": ("System default", None, "system"),
    "roboto": ("Roboto", "Roboto", "local"),
    "open_sans": ("Open Sans", "Open Sans", "local"),
    "lato": ("Lato", "Lato", "local"),
    "montserrat": ("Montserrat", "Montserrat", "local"),
    "raleway": ("Raleway", "Raleway", "local"),
    "inter": ("Inter", "Inter", "google"),
    "poppins": ("Poppins", "Poppins", "google"),
    "nunito": ("Nunito", "Nunito", "google"),
    "manrope": ("Manrope", "Manrope", "google"),
    "plus_jakarta_sans": ("Plus Jakarta Sans", "Plus Jakarta Sans", "google"),
    "dm_sans": ("DM Sans", "DM Sans", "google"),
    "outfit": ("Outfit", "Outfit", "google"),
    "figtree": ("Figtree", "Figtree", "google"),
    "work_sans": ("Work Sans", "Work Sans", "google"),
    "ibm_plex_sans": ("IBM Plex Sans", "IBM Plex Sans", "google"),
    "noto_sans": ("Noto Sans", "Noto Sans", "google"),
    "rubik": ("Rubik", "Rubik", "google"),
    "karla": ("Karla", "Karla", "google"),
    "jost": ("Jost", "Jost", "google"),
}
FONT_SIZES = {
    "xsmall": ("Extra small", "87.5%"),
    "small": ("Small", "93.75%"),
    "medium": ("Default", "100%"),
    "large": ("Large", "106.25%"),
    "xlarge": ("Extra large", "112.5%"),
}
# Menu position (where the apps are listed).
LAYOUTS = {
    "top_menu": "Top menu",
    "sidebar": "Sidebar",
    "icon_bar": "Icon bar",
    "icon_panel": "Icon bar and panel",
    "apps_bar": "Apps bar",
}
THEME_LAYOUTS = {
    "classic": "Classic",
    "workspace": "Workspace",
    "banner": "Banner",
    "aurora": "Aurora",
    "studio": "Studio",
}
TOPBAR_STYLES = {
    "solid": "Solid",
    "light": "Light",
    "glass": "Glass",
}
# Style options; "default" keeps Odoo's own look.
TAB_STYLES = {
    "default": "Default",
    "underline": "Underline",
    "pills": "Pills",
    "segmented": "Segmented",
}
BUTTON_STYLES = {
    "default": "Default",
    "rounded": "Rounded",
    "pill": "Pill",
    "square": "Square",
    "soft": "Soft",
}
FIELD_STYLES = {
    "default": "Underline",
    "filled": "Filled",
    "outlined": "Outlined",
}
CHECKBOX_STYLES = {
    "default": "Square",
    "round": "Round",
}
POPUP_ANIMATIONS = {
    "default": "Default",
    "none": "None",
    "fade": "Fade",
    "zoom": "Zoom",
    "slide_up": "Slide up",
    "slide_end": "Slide in",
}
COLOR_SCHEMES = {
    "light": "Light",
    "dark": "Dark",
    "system": "Follow the device",
}
LOGIN_STYLES = {
    "centered": "Centred card",
    "split": "Split screen with picture",
    "glass": "Frosted card over the picture",
    "panel": "Side panel",
    "minimal": "Minimal",
}
LOGIN_SCHEMES = {
    "light": "Light",
    "dark": "Dark",
    "auto": "Follow the device",
}


# Where the chatter sits in forms: Odoo's rule (beside the form on very wide
# screens), beside it from 1200px wide, or always below.
CHATTER_POSITIONS = {"auto": "Automatic", "side": "Beside the form", "bottom": "Below the form"}


# Claude models for the AI copilot.
COPILOT_MODELS = {
    "claude-opus-5-5": "Claude Opus 5.5",
    "claude-sonnet-5-5": "Claude Sonnet 5.5",
    "claude-haiku-5-5": "Claude Haiku 5.5",
}


class Setting:
    """One theme setting.

    kind: ``choice`` (one of ``choices``), ``color`` (#rrggbb; ``optional``
    allows an empty value), ``font_name`` (a Google font family or empty)
    or ``bool``.
    """

    def __init__(self, kind, default, choices=None, optional=False, body_class=False):
        self.kind = kind
        self.default = default
        self.choices = choices
        self.optional = optional
        # Choice settings shown as a class ``mbt_<key>_<value>`` on <body>.
        self.body_class = body_class

    def clean(self, value):
        """The valid form of ``value``, or None when it is not valid."""
        if self.kind == "choice":
            return value if isinstance(value, str) and value in self.choices else None
        if self.kind == "bool":
            if isinstance(value, bool):
                return value
            return {"1": True, "0": False, "True": True, "False": False}.get(value)
        if not isinstance(value, str):
            return None
        value = value.strip()
        if not value:
            return "" if self.optional else None
        if self.kind == "color":
            return value.lower() if COLOR_RE.match(value) else None
        if self.kind == "font_name":
            return value if FONT_NAME_RE.match(value) else None
        return None

    def to_param(self, value):
        if self.kind == "bool":
            return "1" if value else "0"
        return value or None  # None removes the parameter


SETTINGS = {
    "color_preset": Setting("choice", "harbour", choices={**COLOR_PRESETS, "custom": None}),
    "primary_color": Setting("color", DEFAULT_PRIMARY_COLOR),
    "secondary_color": Setting("color", DEFAULT_SECONDARY_COLOR),
    # Empty: a lighter shade of the primary colour is used in dark mode.
    "dark_primary_color": Setting("color", "", optional=True),
    "font_family": Setting("choice", "system", choices=FONTS),
    # Any Google font; replaces font_family when set.
    "custom_font": Setting("font_name", "", optional=True),
    "font_size": Setting("choice", "medium", choices=FONT_SIZES),
    "theme_layout": Setting("choice", "classic", choices=THEME_LAYOUTS, body_class=True),
    "layout": Setting("choice", "top_menu", choices=LAYOUTS, body_class=True),
    "topbar_style": Setting("choice", "solid", choices=TOPBAR_STYLES, body_class=True),
    "tab_style": Setting("choice", "default", choices=TAB_STYLES, body_class=True),
    "button_style": Setting("choice", "default", choices=BUTTON_STYLES, body_class=True),
    "field_style": Setting("choice", "default", choices=FIELD_STYLES, body_class=True),
    "checkbox_style": Setting("choice", "default", choices=CHECKBOX_STYLES, body_class=True),
    "popup_animation": Setting("choice", "default", choices=POPUP_ANIMATIONS, body_class=True),
    "color_scheme": Setting("choice", "light", choices=COLOR_SCHEMES),
    "login_style": Setting("choice", "centered", choices=LOGIN_STYLES),
    "login_color_scheme": Setting("choice", "light", choices=LOGIN_SCHEMES),
    "chatter_position": Setting("choice", "auto", choices=CHATTER_POSITIONS, body_class=True),
    # Search box above the lines of one2many lists (order lines, ...).
    "line_search": Setting("bool", True),
    # Eye button on list rows: the record opens in a pop-up.
    "record_preview": Setting("bool", False),
    # PDF reports open in a preview before downloading.
    "print_preview": Setting("bool", False),
    # Top bar menus: the user's own bookmarks, and the interface language.
    "bookmarks": Setting("bool", True),
    "language_switcher": Setting("bool", True),
    # Branding switches. Off keeps Odoo's own links and messages.
    # "Powered by Odoo" on the login page and website or portal footers.
    "hide_powered_by": Setting("bool", False, body_class=True),
    # "Manage Databases" link on the login page (the page itself stays
    # reachable: set list_db = False in the server configuration for that).
    "hide_database_manager": Setting("bool", False),
    # "Help" in the user menu (odoo.com support).
    "hide_help_link": Setting("bool", False, body_class=True),
    # "My Subscription" in the user menu (odoo.com account).
    "hide_odoo_account": Setting("bool", False, body_class=True),
    # Odoo Community: Enterprise-only settings and their "Enterprise" badge.
    # Odoo Enterprise: the Studio promotion icon in the top bar.
    "hide_upgrade_prompts": Setting("bool", False, body_class=True),
    # Colours outside the backend.
    # Installed app (PWA): title bar, splash screen and browser toolbar.
    "pwa_colors": Setting("bool", True),
    # Customer portal pages (without the Website app, which has its own theme).
    "portal_colors": Setting("bool", False),
    # Point of Sale buttons and highlights.
    "pos_colors": Setting("bool", False),
    # AI copilot (Claude): a chat panel for every internal user. The API key
    # is a separate system parameter, never sent to the browser (copilot.py).
    "copilot": Setting("bool", False),
    "copilot_model": Setting("choice", "claude-opus-5-5", choices=COPILOT_MODELS),
}


def default_theme_values():
    return {key: setting.default for key, setting in SETTINGS.items()}


def get_theme_values(env):
    """Return every theme setting, falling back to the default for any
    missing or invalid value (e.g. one edited by hand in System Parameters)."""
    get_str = env["ir.config_parameter"].sudo().get_str
    values = {}
    for key, setting in SETTINGS.items():
        value = setting.clean(get_str(PARAM_PREFIX + key) or "")
        values[key] = setting.default if value is None else value
    return values


def check_theme_values(env, values):
    """Validate a complete or partial set of values sent by the browser.

    Return them cleaned; raise ValidationError on an unknown key or a bad value.
    """
    if not isinstance(values, dict):
        raise ValidationError(env._("The theme settings must be a dictionary."))
    cleaned = {}
    for key, value in values.items():
        setting = SETTINGS.get(key)
        if setting is None:
            raise ValidationError(env._("Unknown theme setting: %s", key))
        clean = setting.clean(value)
        if clean is None:
            raise ValidationError(env._("Invalid value for the theme setting %(key)s: %(value)r",
                                        key=key, value=value))
        cleaned[key] = clean
    return cleaned


def body_class(key, value):
    """``mbt_<key>_<value>`` for a choice, ``mbt_<key>`` for a switch that is
    on, None for one that is off. Same rule in theme_plugin.js."""
    if SETTINGS[key].kind == "bool":
        return f"mbt_{key}" if value else None
    return f"mbt_{key}_{value}"


def body_classes(values):
    """Classes for <body> describing the theme, also set by the browser
    (theme_plugin.js) when settings are previewed."""
    classes = (body_class(key, values[key]) for key, setting in SETTINGS.items() if setting.body_class)
    return " ".join(cls for cls in classes if cls)


# ---------------------------------------------------------------------------
# Stylesheet
# ---------------------------------------------------------------------------

def _rgb(hex_color):
    return tuple(int(hex_color[i:i + 2], 16) for i in (1, 3, 5))


def _hex(rgb):
    return "#{:02x}{:02x}{:02x}".format(*rgb)


def _luminance(rgb):
    def channel(c):
        c /= 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (channel(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _text_on(rgb):
    """Black or white, whichever reads better on the given background."""
    return "#ffffff" if _luminance(rgb) < 0.4 else "#111827"


def _lighten(rgb, ratio):
    return tuple(round(c + (255 - c) * ratio) for c in rgb)


def _contrast(rgb, other_rgb):
    """WCAG contrast ratio of two colours (1 to 21)."""
    light, dark = sorted((_luminance(rgb), _luminance(other_rgb)), reverse=True)
    return (light + 0.05) / (dark + 0.05)


def _color_vars(name, hex_color):
    rgb = _rgb(hex_color)
    return (
        f"  --mbt-{name}: {_hex(rgb)};\n"
        f"  --mbt-{name}-rgb: {rgb[0]}, {rgb[1]}, {rgb[2]};\n"
        f"  --mbt-on-{name}: {_text_on(rgb)};\n"
    )


# Background of the backend in dark mode (see primary_variables.dark.scss)
# and of the dark top bar (see theme.scss).
DARK_BACKGROUND = "#1a1c22"
DARK_CHROME_BASE = "#16181d"
# Background of views (form sheets, lists) in dark mode, and of the lighter
# surfaces on top of them (dropdowns, popovers).
DARK_VIEW_BACKGROUND = "#23262f"
DARK_RAISED_BACKGROUND = "#3a3b41"
# Contrast wanted in dark mode for text in the primary colour (on every dark
# surface) and for the text on primary buttons: the WCAG AA minimum.
DARK_CONTRAST = 4.5


def dark_primary_colors(values):
    """(fill, text): the primary colour in dark mode as the background of
    buttons and other fills, and as text, links and lines on the dark views.

    A single lighter shade can't do both: light enough to read on the dark
    views, it is too light behind white button text.
    """
    if values["dark_primary_color"]:
        fill = _rgb(values["dark_primary_color"])
    else:
        # Up to 25% lighter while the button text keeps its contrast; bright
        # colours (saffron, jade) are darkened a little instead.
        primary = _rgb(values["primary_color"])
        shades = [_lighten(primary, ratio / 100) for ratio in range(25, -1, -5)]
        shades += [_mix(primary, (0, 0, 0), 1 - ratio / 100) for ratio in range(5, 35, 5)]
        fill = next(
            (shade for shade in shades if _contrast(shade, _rgb(_text_on(shade))) >= DARK_CONTRAST),
            primary,
        )
    surfaces = (_rgb(DARK_VIEW_BACKGROUND), _rgb(DARK_RAISED_BACKGROUND))
    text = next(
        (shade for shade in (_lighten(fill, step / 20) for step in range(21))
         if all(_contrast(shade, surface) >= DARK_CONTRAST for surface in surfaces)),
        (255, 255, 255),
    )
    return _hex(fill), _hex(text)


def _mix(rgb, other_rgb, ratio):
    """``ratio`` of ``rgb`` and the rest of ``other_rgb``, like CSS color-mix."""
    return tuple(round(a * ratio + b * (1 - ratio)) for a, b in zip(rgb, other_rgb))


def chrome_color(values, dark=False):
    """Colour of the backend top bar, for the browser's and the installed
    app's title bar (``theme-color``). Mirrors --mbt-chrome in theme.scss
    and the layouts/*.scss files."""
    if not values["pwa_colors"]:
        return None
    if values["topbar_style"] != "solid":
        return DARK_BACKGROUND if dark else "#ffffff"
    if not dark:
        return values["primary_color"]
    fill, _text = dark_primary_colors(values)
    return _hex(_mix(_rgb(fill), _rgb(DARK_CHROME_BASE), 0.3))


def font_family(values):
    """(CSS family name or None, loaded from Google Fonts)."""
    if values["custom_font"]:
        return values["custom_font"], True
    _label, family, source = FONTS[values["font_family"]]
    return family, source == "google"


def build_theme_css(values):
    """Render the theme settings as CSS custom properties.

    ``values`` must be cleaned (``get_theme_values`` or ``check_theme_values``
    over the defaults): only hex colours, fixed choices and font names
    matching FONT_NAME_RE reach the stylesheet.
    """
    family, from_google = font_family(values)
    font_stack = f'"{family}", {SYSTEM_STACK}' if family else SYSTEM_STACK
    css = ""
    if from_google:
        css += (
            '@import url("https://fonts.googleapis.com/css2?family='
            f'{quote_plus(family)}:wght@400;500;600;700&display=swap");\n'
        )
    primary, secondary = values["primary_color"], values["secondary_color"]
    dark_fill, dark_text = dark_primary_colors(values)
    css += (
        # --mbt-primary: text, links and lines; --mbt-primary-fill: behind
        # text (buttons, active pills). The same colour in light mode.
        ":root {\n"
        + _color_vars("primary", primary)
        + _color_vars("primary-fill", primary)
        + _color_vars("secondary", secondary)
        + f"  --mbt-font-family: {font_stack};\n"
        + f"  --mbt-font-scale: {FONT_SIZES[values['font_size']][1]};\n"
        + "}\n"
        # Lighter accents so they keep their contrast on dark backgrounds.
        + 'html[data-theme="dark"] {\n'
        + _color_vars("primary", dark_text)
        + _color_vars("primary-fill", dark_fill)
        + _color_vars("secondary", _hex(_lighten(_rgb(secondary), 0.2)))
        + "}\n"
    )
    return css


# ---------------------------------------------------------------------------
# Browser API (theme drawer)
# ---------------------------------------------------------------------------

BRANDING_FIELDS = {
    "brand_name": "mbt_brand_name",
    "logo": "mbt_logo",
    "favicon": "mbt_favicon",
    "login_background": "mbt_login_background",
    "app_icon": "mbt_app_icon",
}


class MbtTheme(models.AbstractModel):
    _name = "mbt.theme"
    _description = "Backend Theme Settings"

    @api.model
    def _switch_on(self, key):
        """Whether the switch ``key`` is on; for templates (login page, website)."""
        return bool(get_theme_values(self.env)[key])

    def _check_theme_admin(self):
        if not self.env.user.has_group("base.group_system"):
            raise AccessError(self.env._("Only administrators can change the backend theme."))

    @api.model
    def get_settings(self):
        """Everything the theme drawer needs."""
        self._check_theme_admin()
        company = self.env.company
        return {
            "values": get_theme_values(self.env),
            "defaults": default_theme_values(),
            "presets": [
                {"key": key, "label": label, "primary": primary, "secondary": secondary}
                for key, (label, primary, secondary) in COLOR_PRESETS.items()
            ],
            "fonts": [
                {"key": key, "label": label, "family": family, "google": source == "google"}
                for key, (label, family, source) in FONTS.items()
            ],
            "branding": {
                "company_name": company.name,
                **company._mbt_branding(),
            },
            "copilot": self._copilot_info(),
        }

    def _copilot_info(self):
        """API key status for the drawer (never the key itself)."""
        key = self.env["mbt.copilot"]._api_key()
        return {
            "key_hint": f"…{key[-4:]}" if key else None,
            "env_key": bool(os.environ.get("ANTHROPIC_API_KEY")),
            "models": [{"key": code, "label": label} for code, label in COPILOT_MODELS.items()],
        }

    @api.model
    def preview_css(self, values):
        """Stylesheet for unsaved values, shown while the drawer is open."""
        self._check_theme_admin()
        return build_theme_css({**get_theme_values(self.env), **check_theme_values(self.env, values)})

    @api.model
    def save_settings(self, values, branding=None, copilot_api_key=None):
        """Save theme values (for every user) and the current company's branding.

        ``branding`` maps brand_name to a string, and logo, favicon and
        login_background to base64 content, False to remove it, or None
        (or absent) to keep it. ``copilot_api_key``: a new key, "" to remove
        the saved one, None to keep it.
        """
        self._check_theme_admin()
        cleaned = check_theme_values(self.env, values)
        icp = self.env["ir.config_parameter"].sudo()
        old_scheme = get_theme_values(self.env)["color_scheme"]
        for key, value in cleaned.items():
            icp.set_str(PARAM_PREFIX + key, SETTINGS[key].to_param(value))
        if branding:
            self._save_branding(branding)
        if copilot_api_key is not None:
            if not isinstance(copilot_api_key, str) or len(copilot_api_key) > 300:
                raise ValidationError(self.env._("Invalid API key."))
            icp.set_str(PARAM_PREFIX + "copilot_api_key", copilot_api_key.strip() or None)
        new_values = get_theme_values(self.env)
        if new_values["color_scheme"] != old_scheme:
            # Users who follow the company default must see the new default.
            self.env["res.users"].sudo().search([
                ("share", "=", False), ("mbt_color_scheme", "=", "default"),
            ])._mbt_sync_enterprise_scheme()
        return {
            "values": new_values,
            "branding": self.env.company._mbt_branding(),
            "copilot": self._copilot_info(),
        }

    def _save_branding(self, branding):
        vals = {}
        for key, value in branding.items():
            field_name = BRANDING_FIELDS.get(key)
            if field_name is None:
                raise ValidationError(self.env._("Unknown branding setting: %s", key))
            if key == "brand_name":
                vals[field_name] = (value or "").strip()[:64] or False
            elif value is False:
                vals[field_name] = False
            elif value is not None:
                try:
                    base64.b64decode(value, validate=True)
                except (binascii.Error, TypeError, ValueError) as e:
                    raise ValidationError(self.env._("The picture could not be read.")) from e
                vals[field_name] = value
        if vals:
            self.env.company.write(vals)
