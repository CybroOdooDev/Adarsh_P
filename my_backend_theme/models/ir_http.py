from odoo import models
from odoo.http import request

from odoo.addons.my_backend_theme.models.theme import body_classes, get_theme_values
from odoo.addons.my_backend_theme.models.res_users import OS_SCHEME_COOKIE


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
        branding = self.env.company.sudo()._mbt_branding()
        context["mbt"] = {
            "body_classes": body_classes(values),
            "follows_device": user._mbt_color_scheme_preference() == "system",
            "brand_name": branding["brand_name"],
            "favicon_url": branding["favicon_url"],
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
        return info
