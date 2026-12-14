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
from odoo import models
from odoo.http import request

from .theme import (
    body_classes, build_theme_css, chrome_color, get_theme_values,
)
from .res_users import OS_SCHEME_COOKIE


class IrHttp(models.AbstractModel):
    _inherit = "ir.http"

    def color_scheme(self):
        """Pick the light or dark backend stylesheet for the current user.

        Used by ``web.webclient_bootstrap``; with Odoo Enterprise it selects
        Enterprise's own dark bundle.
        """
        user = self.env.user
        if request and user and user._is_internal():
            return user._mbt_effective_color_scheme(request.httprequest.cookies.get(OS_SCHEME_COOKIE))
        return super().color_scheme()

    def webclient_rendering_context(self):
        context = super().webclient_rendering_context()
        user = self.env.user
        values = get_theme_values(self.env)
        company = self.env.company.sudo()
        branding = company._mbt_branding()
        context["mbt"] = {
            "body_classes": body_classes(values),
            "follows_device": user._mbt_color_scheme_preference() == "system",
            "brand_name": branding["brand_name"],
            "favicon_url": branding["favicon_url"],
            # Browser toolbar and installed app title bar (None: Odoo's own).
            "theme_color": chrome_color(values, dark=self.color_scheme() == "dark"),
            "apple_touch_icon": company._mbt_app_icon_url(180),
            # Odoo Enterprise ships a complete dark stylesheet and registers
            # ``color_scheme`` on user settings; Community gets ours.
            "own_dark_bundle": "color_scheme" not in self.env["res.users.settings"]._fields,
        }
        return context

    def session_info(self):
        info = super().session_info()
        user = self.env.user
        if user and user._is_internal():
            values = get_theme_values(self.env)
            branding = self.env.company.sudo()._mbt_branding()
            info["mbt_theme"] = {
                "values": values,
                "brand_name": branding["brand_name"],
                "logo_url": branding["logo_url"],
            }
            if values["pos_colors"]:
                # The Point of Sale works offline: it gets the stylesheet in
                # the page instead of loading /my_theme/theme.css.
                info["mbt_theme"]["css"] = build_theme_css(values)
        return info
