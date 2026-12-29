# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import fields, models


class FpRecipeAllergen(models.Model):
    """Rolled-up allergen declaration line on a recipe version with source ingredient traceability."""

    _name = 'fp.recipe.allergen'
    _description = 'Recipe Allergen Roll-up'
    _order = 'version_id desc, declaration_type, allergen_id'

    version_id = fields.Many2one(
        'fp.recipe.version', string='Recipe Version', required=True, ondelete='cascade', index=True,
    )
    recipe_id = fields.Many2one(related='version_id.recipe_id', store=True, string='Recipe')
    product_tmpl_id = fields.Many2one(related='version_id.product_tmpl_id', store=True, string='Recipe Product')
    company_id = fields.Many2one(related='version_id.company_id', store=True)
    version_state = fields.Selection(related='version_id.state', store=True, string='Version State')
    allergen_id = fields.Many2one('fp.allergen', string='Allergen', required=True, index=True)
    declaration_type = fields.Selection(
        [('contains', 'Contains'), ('may_contain', 'May Contain')],
        string='Declaration', required=True,
    )
    source_line_ids = fields.Many2many(
        'fp.recipe.line', 'fp_recipe_allergen_line_rel', 'recipe_allergen_id', 'line_id',
        string='Source Lines',
    )
    source_product_ids = fields.Many2many(
        'product.product', 'fp_recipe_allergen_product_rel', 'recipe_allergen_id', 'product_id',
        string='Source Ingredients',
    )
