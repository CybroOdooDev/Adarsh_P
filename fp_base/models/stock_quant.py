# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import fields, models
from odoo.fields import Domain


class StockQuant(models.Model):
    _inherit = 'stock.quant'

    fp_status = fields.Selection(related='lot_id.fp_status', string='Lot Status')

    def _get_gather_domain(self, product_id, location_id, lot_id=None, package_id=None, owner_id=None, strict=False):
        domain = super()._get_gather_domain(product_id, location_id, lot_id, package_id, owner_id, strict)
        if self.env.context.get('fp_exclude_unreleased') and product_id.fp_is_food:
            domain &= Domain('lot_id', '=', False) | Domain('lot_id.fp_status', '=', 'released')
        return domain
