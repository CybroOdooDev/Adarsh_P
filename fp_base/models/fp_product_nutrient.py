# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import fields, models


class FpProductNutrient(models.Model):
    _name = 'fp.product.nutrient'
    _description = 'Product Nutrient Value'
    _order = 'nutrient_id'

    product_tmpl_id = fields.Many2one('product.template', required=True, ondelete='cascade', index=True)
    nutrient_id = fields.Many2one('fp.nutrient', required=True, ondelete='restrict')
    value = fields.Float(string='Per 100 g', digits=(16, 3))
    nutrient_unit = fields.Selection(related='nutrient_id.unit', string='Unit')

    _product_nutrient_uniq = models.Constraint(
        'unique(product_tmpl_id, nutrient_id)', "A nutrient can be listed once per product.",
    )
