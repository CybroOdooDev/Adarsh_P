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
from odoo import api, fields, models
from odoo.exceptions import ValidationError
from odoo.tools.image import binary_to_image

from .theme import get_theme_values

# Raster formats only: an uploaded SVG could carry scripts.
ALLOWED_IMAGE_TYPES = {
    "image/png", "image/jpeg", "image/gif", "image/webp", "image/vnd.microsoft.icon",
}
IMAGE_FIELDS = ("mbt_logo", "mbt_favicon", "mbt_login_background", "mbt_app_icon")
# The app icon is resized to PNG for phones and desktops (see controllers/main.py).
APP_ICON_TYPES = {"image/png", "image/jpeg", "image/webp"}
APP_ICON_MIN_SIZE = 192


class ResCompany(models.Model):
    _inherit = "res.company"

    mbt_brand_name = fields.Char(
        string="Brand Name",
        help="Shown in the browser tab, the sidebar and on the login page.",
    )
    mbt_logo = fields.Binary(string="Backend Logo", attachment=True)
    mbt_favicon = fields.Binary(string="Backend Favicon", attachment=True)
    mbt_login_background = fields.Binary(string="Login Picture", attachment=True)
    mbt_app_icon = fields.Binary(
        string="App Icon", attachment=True,
        help="Icon of Odoo installed as an app on phones and desktops.",
    )

    @api.constrains(*IMAGE_FIELDS)
    def _check_mbt_images(self):
        for company in self:
            for field_name in IMAGE_FIELDS:
                value = company[field_name]  # a BinaryValue (raw content)
                if not value:
                    continue
                mimetype = value.mimetype
                if mimetype not in ALLOWED_IMAGE_TYPES:
                    raise ValidationError(self.env._(
                        "%(field)s must be a PNG, JPEG, GIF, WebP or ICO picture (got %(mimetype)s).",
                        field=company._fields[field_name].string,
                        mimetype=mimetype,
                    ))
            icon = company.mbt_app_icon
            if icon:
                if icon.mimetype not in APP_ICON_TYPES:
                    raise ValidationError(self.env._("The app icon must be a PNG, JPEG or WebP picture."))
                width, height = binary_to_image(icon).size
                if min(width, height) < APP_ICON_MIN_SIZE:
                    raise ValidationError(self.env._(
                        "The app icon must be at least %(size)s × %(size)s pixels (512 × 512 looks best).",
                        size=APP_ICON_MIN_SIZE,
                    ))

    def _mbt_unique(self):
        return int(self.write_date.timestamp()) if self.write_date else 0

    def _mbt_image_url(self, field_name):
        self.ensure_one()
        if not self.sudo()[field_name]:
            return None
        return f"/my_theme/image/{self.id}/{field_name}?unique={self._mbt_unique()}"

    def _mbt_branding(self):
        """Branding shown on the login page and in the backend shell."""
        self.ensure_one()
        return {
            "brand_name": self.mbt_brand_name or None,
            "logo_url": self._mbt_image_url("mbt_logo"),
            "favicon_url": self._mbt_image_url("mbt_favicon"),
            "login_background_url": self._mbt_image_url("mbt_login_background"),
            "app_icon_url": self._mbt_image_url("mbt_app_icon"),
        }

    def _mbt_app_icon_url(self, size):
        """The app icon as a square PNG of ``size`` pixels, or None."""
        self.ensure_one()
        if not self.sudo().mbt_app_icon:
            return None
        return f"/my_theme/app_icon/{self.id}/{size}?unique={self._mbt_unique()}"

    def _mbt_login_values(self):
        """Everything web.login needs (see views/login_templates.xml)."""
        values = get_theme_values(self.env)
        return {
            **self._mbt_branding(),
            "style": values["login_style"],
            "scheme": values["login_color_scheme"],
        }
