# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import fields, models


class StockLocation(models.Model):
    _inherit = 'stock.location'

    fp_is_blocked = fields.Boolean(
        string='Blocked location', help="Quarantine or blocked stock: held and expired lots may be moved here.",
    )
    fp_storage_class_ids = fields.Many2many(
        'fp.storage.class', 'fp_storage_class_location_rel', 'location_id', 'storage_class_id',
        string='Storage classes',
        help="Product storage classes this location accepts. Leave empty to accept any class.",
    )
