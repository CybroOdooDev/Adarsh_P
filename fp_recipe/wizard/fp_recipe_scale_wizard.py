# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import Command, api, fields, models


class FpRecipeScaleWizard(models.TransientModel):
    """Interactive recipe scaling by target output quantity or by limiting ingredient."""

    _name = 'fp.recipe.scale.wizard'
    _description = 'Scale Recipe'

    version_id = fields.Many2one('fp.recipe.version', string='Recipe Version', required=True)
    mode = fields.Selection([
        ('output', 'By Output Quantity'),
        ('ingredient', 'By Limiting Ingredient'),
    ], default='output', required=True)
    wanted_output_qty = fields.Float(string='Wanted Output Quantity', default=100.0, digits='Product Unit')
    output_uom_id = fields.Many2one('uom.uom', string='Output Unit')
    limiting_line_id = fields.Many2one(
        'fp.recipe.line', string='Limiting Ingredient',
        domain="[('version_id', '=', version_id), ('line_type', '=', 'ingredient')]",
    )
    available_qty = fields.Float(string='Available Quantity', default=100.0, digits='Product Unit')
    ingredient_uom_id = fields.Many2one('uom.uom', string='Ingredient Unit')

    scale_factor = fields.Float(string='Scale Factor', compute='_compute_scaled_lines', digits=(16, 4))
    resulting_output_qty = fields.Float(
        string='Resulting Output', compute='_compute_scaled_lines', digits='Product Unit',
    )
    resulting_uom_id = fields.Many2one('uom.uom', compute='_compute_scaled_lines')
    limiting_product_id = fields.Many2one(
        'product.product', string='Limiting Product', compute='_compute_scaled_lines',
    )
    line_ids = fields.One2many(
        'fp.recipe.scale.wizard.line', 'wizard_id', string='Scaled Lines', compute='_compute_scaled_lines',
    )

    @api.onchange('version_id')
    def _onchange_version_id(self):
        if self.version_id:
            self.output_uom_id = self.version_id.uom_id
            if not self.wanted_output_qty:
                self.wanted_output_qty = self.version_id.expected_output_qty or self.version_id.batch_size
            first_ing = self.version_id.line_ids.filtered(lambda l: l.line_type == 'ingredient')[:1]
            if first_ing:
                self.limiting_line_id = first_ing
                self.ingredient_uom_id = first_ing.uom_id
                self.available_qty = first_ing.quantity

    @api.onchange('limiting_line_id')
    def _onchange_limiting_line_id(self):
        if self.limiting_line_id:
            self.ingredient_uom_id = self.limiting_line_id.uom_id
            if not self.available_qty:
                self.available_qty = self.limiting_line_id.quantity

    @api.depends(
        'version_id', 'mode', 'wanted_output_qty', 'output_uom_id',
        'limiting_line_id', 'available_qty', 'ingredient_uom_id',
    )
    def _compute_scaled_lines(self):
        for wizard in self:
            result = None
            if wizard.version_id:
                if wizard.mode == 'output' and wizard.wanted_output_qty > 0:
                    result = wizard.version_id.scale_by_output(
                        wizard.wanted_output_qty, uom=wizard.output_uom_id or wizard.version_id.uom_id,
                    )
                elif (wizard.mode == 'ingredient' and wizard.limiting_line_id
                      and wizard.limiting_line_id.quantity > 0 and wizard.available_qty > 0):
                    result = wizard.version_id.scale_by_ingredient(
                        wizard.limiting_line_id,
                        wizard.available_qty,
                        uom=wizard.ingredient_uom_id or wizard.limiting_line_id.uom_id,
                    )
            if not result:
                wizard.scale_factor = 0.0
                wizard.resulting_output_qty = 0.0
                wizard.resulting_uom_id = wizard.version_id.uom_id if wizard.version_id else False
                wizard.limiting_product_id = False
                wizard.line_ids = [Command.clear()]
                continue

            wizard.scale_factor = result['scale_factor']
            wizard.resulting_output_qty = result['expected_output_qty']
            wizard.resulting_uom_id = result['product_uom_id']
            wizard.limiting_product_id = result['limiting_product_id']
            wizard.line_ids = [Command.clear()] + [
                Command.create({
                    'product_id': row['product_id'],
                    'line_type': row['line_type'],
                    'base_qty': row['base_qty'],
                    'scaled_qty': row['scaled_qty'],
                    'uom_id': row['uom_id'],
                    'is_limiting': row['is_limiting'],
                })
                for row in result['lines']
            ]


class FpRecipeScaleWizardLine(models.TransientModel):
    _name = 'fp.recipe.scale.wizard.line'
    _description = 'Scaled Recipe Line'

    wizard_id = fields.Many2one('fp.recipe.scale.wizard', required=True, ondelete='cascade')
    product_id = fields.Many2one('product.product', string='Material', readonly=True)
    line_type = fields.Selection([('ingredient', 'Ingredient'), ('packaging', 'Packaging')], readonly=True)
    base_qty = fields.Float(string='Base Qty', digits='Product Unit', readonly=True)
    scaled_qty = fields.Float(string='Scaled Qty', digits='Product Unit', readonly=True)
    uom_id = fields.Many2one('uom.uom', string='Unit', readonly=True)
    is_limiting = fields.Boolean(string='Limiting', readonly=True)
