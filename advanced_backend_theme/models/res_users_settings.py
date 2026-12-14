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


class ResUsersSettings(models.Model):
    _inherit = "res.users.settings"

    def write(self, vals):
        res = super().write(vals)
        # Odoo Enterprise adds ``color_scheme`` here and lets users change it
        # from their preferences; mirror that choice into our own field.
        if vals.get("color_scheme") and not self.env.context.get("mbt_no_scheme_sync"):
            self.user_id.sudo().with_context(mbt_no_scheme_sync=True).write(
                {"mbt_color_scheme": vals["color_scheme"]},
            )
        return res
