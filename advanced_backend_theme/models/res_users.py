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
from odoo import fields, models

from .theme import get_theme_values

# Cookie written by the backend page with the device's preference, used when
# the user's choice is "Follow the device" (see views/webclient_templates.xml).
OS_SCHEME_COOKIE = "mbt_os_scheme"


class ResUsers(models.Model):
    _inherit = "res.users"

    mbt_color_scheme = fields.Selection(
        [
            ("default", "Company default"),
            ("light", "Light"),
            ("dark", "Dark"),
            ("system", "Follow the device"),
        ],
        string="Colour Scheme",
        default="default",
        required=True,
        user_writeable=True,
    )

    def write(self, vals):
        res = super().write(vals)
        if "mbt_color_scheme" in vals and not self.env.context.get("mbt_no_scheme_sync"):
            self._mbt_sync_enterprise_scheme()
        return res

    def _mbt_color_scheme_preference(self):
        """The user's choice with "Company default" resolved: light, dark or system."""
        self.ensure_one()
        if self.mbt_color_scheme == "default":
            return get_theme_values(self.env)["color_scheme"]
        return self.mbt_color_scheme

    def _mbt_effective_color_scheme(self, os_scheme=None):
        """light or dark; ``os_scheme`` is what the device reported, if anything."""
        preference = self._mbt_color_scheme_preference()
        if preference == "system":
            return os_scheme if os_scheme in ("light", "dark") else "light"
        return preference

    def _mbt_sync_enterprise_scheme(self):
        """Odoo Enterprise has its own per-user colour scheme, used by its own
        dark mode code. Keep it equal to ours so both agree."""
        Settings = self.env["res.users.settings"].sudo().with_context(mbt_no_scheme_sync=True)
        if "color_scheme" not in Settings._fields:
            return
        for user in self:
            settings = Settings._find_or_create_for_user(user)
            preference = user._mbt_color_scheme_preference()
            if settings.color_scheme != preference:
                settings.color_scheme = preference
