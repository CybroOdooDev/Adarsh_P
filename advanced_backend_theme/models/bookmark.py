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
import re

from odoo import api, fields, models
from odoo.exceptions import ValidationError

# A page of the backend: /odoo, /odoo/... with an optional query and anchor.
# Nothing else (other sites, javascript: links, //host, spaces).
BOOKMARK_URL_RE = re.compile(r"^/odoo(?:[/?#][^\s\\]*)?$")
MAX_BOOKMARKS = 50


class MbtBookmark(models.Model):
    """A page of the backend a user pinned in the top bar's bookmark menu.

    Each user only sees and changes their own (see security/security.xml).
    """

    _name = "mbt.bookmark"
    _description = "Backend Bookmark"
    _order = "sequence, id"

    name = fields.Char(required=True)
    url = fields.Char(string="URL", required=True)
    sequence = fields.Integer(default=10)
    user_id = fields.Many2one(
        "res.users", required=True, index=True, ondelete="cascade",
        default=lambda self: self.env.user,
    )

    @api.constrains("url")
    def _check_url(self):
        for bookmark in self:
            if "//" in bookmark.url or not BOOKMARK_URL_RE.match(bookmark.url):
                raise ValidationError(self.env._("A bookmark must point to a page of this database (/odoo/...)."))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if "name" in vals:
                vals["name"] = (vals["name"] or "").strip()[:128]
        bookmarks = super().create(vals_list)
        for user in bookmarks.user_id:
            if self.search_count([("user_id", "=", user.id)]) > MAX_BOOKMARKS:
                raise ValidationError(self.env._("You can keep up to %s bookmarks.", MAX_BOOKMARKS))
        return bookmarks

    def write(self, vals):
        if "name" in vals:
            vals["name"] = (vals["name"] or "").strip()[:128]
        if "user_id" in vals and not self.env.su:
            raise ValidationError(self.env._("A bookmark cannot be given to another user."))
        return super().write(vals)
