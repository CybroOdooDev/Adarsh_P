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


class IrUiView(models.Model):
    """Extended only so that upgrading this module re-initialises the
    ``ir_ui_view`` table, as core modules that add views do (web, mail,
    html_editor).

    During ``-u advanced_backend_theme`` the registry is built module by module, and
    this module loads before ``website``. Without this extension, a view that
    is new in an upgrade is inserted while ``website``'s required
    ``visibility`` column is still NOT NULL but unknown to the ORM, and the
    upgrade fails. Re-initialising the table relaxes that constraint (see
    ``BaseModel._check_removed_columns``) until ``website`` restores it.
    """

    _inherit = "ir.ui.view"
