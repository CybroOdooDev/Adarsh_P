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
import hashlib
import io

from PIL import Image

from odoo.http import Controller, request, route
from odoo.tools.image import binary_to_image

from .webmanifest import APP_ICON_SIZES
from ..models.res_company import IMAGE_FIELDS
from ..models.theme import build_theme_css, get_theme_values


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

    # Public: browsers fetch app icons without the session.
    @route("/my_theme/app_icon/<int:company_id>/<int:size>", type="http",
           auth="public", methods=["GET"], readonly=True, save_session=False)
    def app_icon(self, company_id, size, unique=None):
        """The company's app icon as a square PNG of ``size`` pixels.

        A picture that is not square is centred on a transparent square; the
        180 px one (iPhone and iPad home screens) gets a white background,
        because iOS shows transparency as black.
        """
        company = request.env["res.company"].sudo().browse(company_id).exists()
        if size not in (180, *APP_ICON_SIZES) or not company or not company.mbt_app_icon:
            raise request.not_found()
        picture = binary_to_image(company.mbt_app_icon).convert("RGBA")
        side = max(picture.size)
        background = (255, 255, 255, 255) if size == 180 else (0, 0, 0, 0)
        square = Image.new("RGBA", (side, side), background)
        square.alpha_composite(picture, ((side - picture.width) // 2, (side - picture.height) // 2))
        square = square.resize((size, size), Image.Resampling.LANCZOS)
        output = io.BytesIO()
        square.save(output, format="PNG", optimize=True)
        cache = "public, max-age=31536000, immutable" if unique else "no-cache"
        return request.make_response(output.getvalue(), headers=[
            ("Content-Type", "image/png"),
            ("Cache-Control", cache),
        ])
