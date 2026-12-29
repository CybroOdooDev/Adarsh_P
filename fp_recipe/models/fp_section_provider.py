# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import api, models


class FpSectionProvider(models.AbstractModel):
    _inherit = 'fp.section.provider'

    @api.model
    def _resolve_recipe_version(self, batch):
        if not batch:
            return self.env['fp.recipe.version']
        if batch._name == 'fp.recipe.version':
            return batch
        for attr in ('fp_recipe_version_id', 'recipe_version_id'):
            ver = getattr(batch, attr, False)
            if ver:
                return ver
        production = getattr(batch, 'production_id', False)
        if production and getattr(production, 'fp_recipe_version_id', False):
            return production.fp_recipe_version_id
        bom = getattr(batch, 'bom_id', False)
        if bom and getattr(bom, 'fp_recipe_version_id', False):
            return bom.fp_recipe_version_id
        product = getattr(batch, 'product_id', False)
        if product:
            company = getattr(batch, 'company_id', False) or self.env.company
            return self.env['fp.recipe.version'].sudo().search([
                ('state', '=', 'active'),
                ('product_tmpl_id', '=', product.product_tmpl_id.id),
                ('company_id', '=', company.id),
            ], limit=1)
        return self.env['fp.recipe.version']

    @api.model
    def _fp_sections(self, batch):
        sections = super()._fp_sections(batch)
        version = self._resolve_recipe_version(batch)
        if not version:
            return sections

        approval_info = self.env._("Pending")
        if version.approved_by:
            approval_info = self.env._(
                "%(user)s on %(date)s (%(reason)s)",
                user=version.approved_by.name,
                date=version.approved_date or '',
                reason=version.approval_reason or '',
            )
        ingredients_summary = ', '.join(
            f"{line.product_id.display_name}: {line.quantity} {line.uom_id.name}"
            for line in version.line_ids.filtered(lambda l: l.line_type == 'ingredient')
        ) or self.env._("None")
        contains = ', '.join(version.allergen_ids.mapped('name')) or self.env._("None")
        may_contain = ', '.join(version.may_contain_allergen_ids.mapped('name')) or self.env._("None")

        shelf_life = self.env._("Not established")
        if version.shelf_life_days:
            shelf_life = self.env._(
                "%(days)s days (%(study)s)", days=version.shelf_life_days, study=version.shelf_life_study_id.name)

        sections.append({
            'sequence': 10,
            'module': 'fp_recipe',
            'title': self.env._("Recipe and Formulation"),
            'lines': [
                {'label': self.env._("Recipe"), 'value': f"{version.recipe_id.code} - {version.recipe_id.name}"},
                {'label': self.env._("Version"), 'value': f"v{version.version_number} ({version.state})"},
                {'label': self.env._("QA Approval"), 'value': approval_info},
                {'label': self.env._("Batch Size"), 'value': f"{version.batch_size} {version.uom_id.name}"},
                {'label': self.env._("Target Yield"), 'value': f"{version.target_yield_pct:.2f}%"},
                {'label': self.env._("Ingredients"), 'value': ingredients_summary},
                {'label': self.env._("Allergens (Contains)"), 'value': contains},
                {'label': self.env._("Allergens (May Contain)"), 'value': may_contain},
                {'label': self.env._("Approved Shelf Life"), 'value': shelf_life},
            ],
        })
        return sections
