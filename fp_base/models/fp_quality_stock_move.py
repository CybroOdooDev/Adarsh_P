# -*- coding: utf-8 -*-
from odoo import fields, models


class StockMove(models.Model):
    _inherit = 'stock.move'

    def write(self, vals):
        """Keep the lot quantity of an open QC check equal to the quantity of its move."""
        result = super().write(vals)
        if 'product_uom_qty' in vals:
            self._fp_sync_check_quantity()
        return result

    def _fp_sync_check_quantity(self):
        """Set the lot quantity of the open checks of these moves to the move quantity."""
        checks = self.env['fp.quality.check'].sudo().search([
            ('move_id', 'in', self.ids), ('state', 'in', ('draft', 'in_progress'))])
        checks._fp_follow_move_quantity()
