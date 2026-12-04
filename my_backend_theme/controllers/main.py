import hashlib

from odoo.http import Controller, request, route

from odoo.addons.my_backend_theme.models.res_config_settings import (
    FONT_STACKS,
    get_theme_values,
)


def build_theme_css(values):
    """Render the theme settings as CSS custom properties.

    Every value has already been validated by ``get_theme_values`` (hex
    colours, fixed font stacks), so nothing user-typed is written verbatim.
    """
    return (
        ":root {\n"
        f"  --mbt-primary: {values['primary_color']};\n"
        f"  --mbt-secondary: {values['secondary_color']};\n"
        f"  --mbt-font-family: {FONT_STACKS[values['font_family']]};\n"
        "}\n"
    )


class ThemeController(Controller):

    # Public so the login page (no session yet) can use the same stylesheet.
    # The content is only colours and a font name, nothing confidential.
    @route("/my_theme/theme.css", type="http", auth="public", methods=["GET"],
           readonly=True, save_session=False)
    def theme_css(self):
        css = build_theme_css(get_theme_values(request.env))
        response = request.make_response(css, headers=[
            ("Content-Type", "text/css; charset=utf-8"),
            # Revalidate on every load; the ETag turns that into a cheap 304.
            ("Cache-Control", "no-cache"),
        ])
        response.set_etag(hashlib.sha256(css.encode()).hexdigest())
        return response.make_conditional(request.httprequest)
