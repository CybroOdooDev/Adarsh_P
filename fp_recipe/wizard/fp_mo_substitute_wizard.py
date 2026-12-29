# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models


class FpMoSubstituteWizard(models.TransientModel):
    """Apply a QA-approved ingredient substitute to a Manufacturing Order raw move."""

    _name = 'fp.mo.substitute.wizard'
    _description = 'Apply Approved Substitute to Manufacturing Order'

    production_id = fields.Many2one('mrp.production', string='Manufacturing Order', required=True)
    recipe_version_id = fields.Many2one(related='production_id.fp_recipe_version_id')
    move_id = fields.Many2one(
        'stock.move', string='Component Move', required=True,
        domain="[('raw_material_production_id', '=', production_id), ('state', 'not in', ('done', 'cancel'))]",
    )
    move_product_id = fields.Many2one(related='move_id.product_id')
    substitute_id = fields.Many2one(
        'fp.recipe.substitute', string='Approved Substitute', required=True,
        domain="[('version_id', '=', recipe_version_id), ('original_product_id', '=', move_product_id), ('state', '=', 'approved'), ('active', '=', True)]",
    )
    allergen_change = fields.Boolean(related='substitute_id.allergen_change')
    allergen_warning = fields.Text(related='substitute_id.allergen_warning')
    ratio = fields.Float(related='substitute_id.ratio')

    @api.onchange('production_id')
    def _onchange_production_id(self):
        if self.production_id and not self.move_id:
            approved_products = self.production_id.fp_allowed_substitute_ids.mapped('original_product_id')
            self.move_id = self.production_id.move_raw_ids.filtered(
                lambda m: m.state not in ('done', 'cancel') and m.product_id in approved_products
            )[:1]

    def action_apply(self):
        self.ensure_one()
        self.production_id.action_apply_substitute(self.move_id, self.substitute_id)
        return {'type': 'ir.actions.act_window_close'}
