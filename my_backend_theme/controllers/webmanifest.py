from odoo.http import request

from odoo.addons.web.controllers import webmanifest
from odoo.addons.my_backend_theme.models.theme import chrome_color, get_theme_values

# Sizes of the installed app's icons (the 180 one is for iPhones and iPads).
APP_ICON_SIZES = (192, 512)


class WebManifest(webmanifest.WebManifest):
    """Odoo installed as an app (PWA): the theme's name, icon and colours."""

    def _get_webmanifest(self):
        manifest = super()._get_webmanifest()
        env = request.env
        company = env.company.sudo()
        # "Web App Name" in the general settings wins: it was set on purpose.
        if company.mbt_brand_name and not env["ir.config_parameter"].sudo().get_str("web.web_app_name"):
            manifest["name"] = company.mbt_brand_name
        color = chrome_color(get_theme_values(env))
        if color:
            manifest["theme_color"] = manifest["background_color"] = color
        if company.mbt_app_icon:
            manifest["icons"] = [{
                "src": company._mbt_app_icon_url(size),
                "sizes": f"{size}x{size}",
                "type": "image/png",
            } for size in APP_ICON_SIZES]
        return manifest
