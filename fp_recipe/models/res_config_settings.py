# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    group_fp_recipe = fields.Boolean(
        string='Recipes and formulation',
        implied_group='fp_recipe.group_fp_recipe',
        help="Recipe masters, versioning, comparison, scaling, changeover rules, and BoM synchronization.",
    )
    group_fp_recipe_substitute = fields.Boolean(
        string='Ingredient substitutes',
        implied_group='fp_recipe.group_fp_recipe_substitute',
        help="Allow adding and approving ingredient substitutes on recipe versions and manufacturing orders.",
    )
    group_fp_recipe_allergen = fields.Boolean(
        string='Allergen roll-up',
        implied_group='fp_recipe.group_fp_recipe_allergen',
        help="Show the Allergen Roll-up menu, tab, and allergen review alerts on recipe versions.",
    )
    group_fp_recipe_shelf_life = fields.Boolean(
        string='Shelf-life studies',
        implied_group='fp_recipe.group_fp_recipe_shelf_life',
        help="Test recipe versions over time and set the product expiry from the approved result.",
    )
    group_fp_recipe_quality = fields.Boolean(
        string='Specifications and QC templates',
        implied_group='fp_recipe.group_fp_recipe_quality',
        help="Show the Specifications and QC Templates menus of Quality Control.",
    )
    fp_recipe_full_quality_available = fields.Boolean(compute='_compute_fp_recipe_full_quality_available')
    fp_recipe_percentage_tolerance = fields.Float(
        related='company_id.fp_recipe_percentage_tolerance', readonly=False,
    )

    @api.depends('company_id')
    def _compute_fp_recipe_full_quality_available(self):
        """These modules show the switch of the full Quality control feature, which includes both menus."""
        self.fp_recipe_full_quality_available = bool(self.env['ir.module.module'].sudo().search_count([
            ('name', 'in', ('fp_procurement', 'fp_production')), ('state', '=', 'installed')], limit=1))

    def set_values(self):
        if self.fp_recipe_full_quality_available:
            self.group_fp_recipe_quality = False  # its switch is hidden: the full feature decides
        super().set_values()
        self.env['fp.qc.parameter']._fp_sync_shelf_life_parameters()

    @api.onchange('group_fp_recipe')
    def _onchange_group_fp_recipe(self):
        if not self.group_fp_recipe:
            self.group_fp_recipe_substitute = False
            self.group_fp_recipe_allergen = False
            self.group_fp_recipe_shelf_life = False
