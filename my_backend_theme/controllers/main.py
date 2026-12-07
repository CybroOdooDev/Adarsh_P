import hashlib

from odoo.http import Controller, request, route

from odoo.addons.my_backend_theme.models.res_company import IMAGE_FIELDS
from odoo.addons.my_backend_theme.models.theme import build_theme_css, get_theme_values


class ThemeController(Controller):

    # Public so the login page (no session yet) can use the same stylesheet.
    # The content is only colours and font choices, nothing confidential.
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

    # Public: the logo and background appear on the login page.
    @route("/my_theme/image/<int:company_id>/<string:field_name>", type="http",
           auth="public", methods=["GET"], readonly=True, save_session=False)
    def theme_image(self, company_id, field_name, unique=None):
        company = request.env["res.company"].sudo().browse(company_id).exists()
        if field_name not in IMAGE_FIELDS or not company or not company[field_name]:
            raise request.not_found()
        stream = request.env["ir.binary"]._get_image_stream_from(company, field_name)
        # The URL carries ``unique`` (changes on every save), so it can be cached for good.
        return stream.get_response(immutable=bool(unique))
