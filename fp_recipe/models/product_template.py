# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models


class ProductTemplate(models.Model):
    _inherit = 'product.template'

    fp_recipe_ids = fields.One2many('fp.recipe', 'product_tmpl_id', string='Recipes')
    fp_recipe_count = fields.Integer(compute='_compute_fp_recipe_count')
    fp_active_recipe_version_id = fields.Many2one(
        'fp.recipe.version', string='Active Recipe Version',
        compute='_compute_fp_active_recipe_version',
    )

    @api.depends('fp_recipe_ids')
    def _compute_fp_recipe_count(self):
        for tmpl in self:
            tmpl.fp_recipe_count = len(tmpl.fp_recipe_ids)

    @api.depends('fp_recipe_ids.active_version_id')
    def _compute_fp_active_recipe_version(self):
        for tmpl in self:
            active_versions = tmpl.fp_recipe_ids.mapped('active_version_id')
            tmpl.fp_active_recipe_version_id = active_versions[:1]

    def write(self, vals):
        allergen_changed = bool(vals.keys() & {'fp_allergen_ids', 'fp_may_contain_allergen_ids'})
        before = {}
        if allergen_changed:
            for tmpl in self:
                before[tmpl.id] = (set(tmpl.fp_allergen_ids.ids), set(tmpl.fp_may_contain_allergen_ids.ids))
        res = super().write(vals)
        if allergen_changed:
            changed_tmpls = self.filtered(
                lambda t: before.get(t.id) != (set(t.fp_allergen_ids.ids), set(t.fp_may_contain_allergen_ids.ids))
            )
            if changed_tmpls:
                changed_tmpls._fp_notify_ingredient_allergen_change()
        return res

    def _fp_notify_ingredient_allergen_change(self):
        """Refresh Draft/Trial recipes and raise QA review tasks on Approved/Active recipes."""
        variant_ids = self.mapped('product_variant_ids').ids
        if not variant_ids:
            return
        # Substitute allergen differences are stored: recalculate them directly so they
        # never keep the allergens an ingredient had before this change.
        subs = self.env['fp.recipe.substitute'].sudo().with_context(fp_version_system_update=True).search([
            '|', ('original_product_id', 'in', variant_ids), ('substitute_product_id', 'in', variant_ids),
        ])
        if subs:
            subs._compute_allergen_diff()
            subs._compute_open_allergen_warning()
        lines = self.env['fp.recipe.line'].sudo().search([
            ('line_type', '=', 'ingredient'),
            ('product_id', 'in', variant_ids),
        ])
        versions = lines.mapped('version_id')
        draft_or_trial = versions.filtered(lambda v: v.state in ('draft', 'trial'))
        if draft_or_trial:
            draft_or_trial._refresh_allergen_rollup(write_to_product=False)

        locked_versions = versions.filtered(lambda v: v.state in ('qa_approved', 'active'))
        for version in locked_versions:
            version.with_context(
                fp_version_system_update=True,
                fp_reason=self.env._("Ingredient allergen profile changed"),
            ).write({'allergen_review_needed': True})
            self.env['fp.alert'].notify(
                'ingredient_allergen_changed',
                version,
                plant=version.plant_id,
                subject=self.env._("Allergen review needed: %s", version.display_name),
                body=self.env._(
                    "An ingredient in approved recipe version %(ver)s changed its allergen declaration. "
                    "Approved versions are not modified automatically; please review.",
                    ver=version.display_name,
                ),
            )

    def action_view_fp_recipes(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._("Recipes"),
            'res_model': 'fp.recipe',
            'view_mode': 'list,form',
            'domain': [('product_tmpl_id', '=', self.id)],
            'context': {'default_product_tmpl_id': self.id},
        }
