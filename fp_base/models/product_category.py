# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import fields, models


class ProductCategory(models.Model):
    _inherit = 'product.category'

    fp_is_food = fields.Boolean(string='Food category')
    fp_storage_class_id = fields.Many2one('fp.storage.class', string='Default storage class')
    fp_default_lot_status = fields.Selection(
        [('quarantine', 'Quarantine'), ('released', 'Released')], string='Default lot status',
        help="Status a new lot of a food product in this category starts with.",
    )
