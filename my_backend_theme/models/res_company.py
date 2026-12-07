from odoo import api, fields, models
from odoo.exceptions import ValidationError

from odoo.addons.my_backend_theme.models.theme import get_theme_values

# Raster formats only: an uploaded SVG could carry scripts.
ALLOWED_IMAGE_TYPES = {
    "image/png", "image/jpeg", "image/gif", "image/webp", "image/vnd.microsoft.icon",
}
IMAGE_FIELDS = ("mbt_logo", "mbt_favicon", "mbt_login_background")


class ResCompany(models.Model):
    _inherit = "res.company"

    mbt_brand_name = fields.Char(
        string="Brand Name",
        help="Shown in the browser tab, the sidebar and on the login page.",
    )
    mbt_logo = fields.Binary(string="Backend Logo", attachment=True)
    mbt_favicon = fields.Binary(string="Backend Favicon", attachment=True)
    mbt_login_background = fields.Binary(string="Login Picture", attachment=True)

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

    def _mbt_image_url(self, field_name):
        self.ensure_one()
        if not self.sudo()[field_name]:
            return None
        unique = int(self.write_date.timestamp()) if self.write_date else 0
        return f"/my_theme/image/{self.id}/{field_name}?unique={unique}"

    def _mbt_branding(self):
        """Branding shown on the login page and in the backend shell."""
        self.ensure_one()
        return {
            "brand_name": self.mbt_brand_name or None,
            "logo_url": self._mbt_image_url("mbt_logo"),
            "favicon_url": self._mbt_image_url("mbt_favicon"),
            "login_background_url": self._mbt_image_url("mbt_login_background"),
        }

    def _mbt_login_values(self):
        """Everything web.login needs (see views/login_templates.xml)."""
        values = get_theme_values(self.env)
        return {
            **self._mbt_branding(),
            "style": values["login_style"],
            "scheme": values["login_color_scheme"],
        }
