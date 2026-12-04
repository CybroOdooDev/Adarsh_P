from odoo import models


class IrUiView(models.Model):
    """Extended only so that upgrading this module re-initialises the
    ``ir_ui_view`` table, as core modules that add views do (web, mail,
    html_editor).

    During ``-u my_backend_theme`` the registry is built module by module, and
    this module loads before ``website``. Without this extension, a view that
    is new in an upgrade is inserted while ``website``'s required
    ``visibility`` column is still NOT NULL but unknown to the ORM, and the
    upgrade fails. Re-initialising the table relaxes that constraint (see
    ``BaseModel._check_removed_columns``) until ``website`` restores it.
    """

    _inherit = "ir.ui.view"
