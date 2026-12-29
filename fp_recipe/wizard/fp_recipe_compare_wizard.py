# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from html import escape

from odoo import Command, api, fields, models


class FpRecipeCompareWizard(models.TransientModel):
    """Compare two recipe versions side-by-side (lines, header, stages, allergens)."""

    _name = 'fp.recipe.compare.wizard'
    _description = 'Compare Recipe Versions'

    recipe_id = fields.Many2one('fp.recipe', string='Recipe')
    version_a_id = fields.Many2one(
        'fp.recipe.version', string='Version A (Base)', required=True,
        domain="[('recipe_id', '=?', recipe_id)]",
    )
    version_b_id = fields.Many2one(
        'fp.recipe.version', string='Version B (Compared)', required=True,
        domain="[('recipe_id', '=?', recipe_id)]",
    )
    line_diff_ids = fields.One2many(
        'fp.recipe.compare.line', 'wizard_id', string='Line Differences',
        compute='_compute_comparison',
    )
    summary_html = fields.Html(string='Comparison Summary', compute='_compute_comparison')
    has_differences = fields.Boolean(compute='_compute_comparison')

    @api.onchange('recipe_id')
    def _onchange_recipe_id(self):
        if self.recipe_id:
            versions = self.recipe_id.version_ids.sorted('version_number')
            if len(versions) >= 2:
                self.version_a_id = versions[-2]
                self.version_b_id = versions[-1]
            elif len(versions) == 1:
                self.version_a_id = versions[0]
                self.version_b_id = versions[0]

    @api.depends('version_a_id', 'version_b_id')
    def _compute_comparison(self):
        for wizard in self:
            if not wizard.version_a_id or not wizard.version_b_id:
                wizard.line_diff_ids = [Command.clear()]
                wizard.summary_html = False
                wizard.has_differences = False
                continue

            data = wizard.version_a_id.get_comparison_data(wizard.version_b_id)
            wizard.line_diff_ids = [Command.clear()] + [
                Command.create({
                    'product_id': row['product_id'],
                    'line_type': row['line_type'],
                    'change_type': row['change_type'],
                    'qty_a': row['qty_a'],
                    'qty_b': row['qty_b'],
                    'pct_a': row['pct_a'],
                    'pct_b': row['pct_b'],
                    'uom_a_id': row['uom_a'],
                    'uom_b_id': row['uom_b'],
                    'delta_qty': row['delta_qty'],
                    'delta_pct': row['delta_pct'],
                })
                for row in data['lines']
            ]

            parts = []
            if data['header']:
                rows_html = ''.join(
                    f"<tr><td>{escape(str(h['label']))}</td>"
                    f"<td>{escape(str(h['a'] or ''))}</td>"
                    f"<td>{escape(str(h['b'] or ''))}</td></tr>"
                    for h in data['header']
                )
                parts.append(
                    "<h5>Header Changes</h5>"
                    "<table class='table table-sm table-bordered'>"
                    "<thead><tr><th>Field</th><th>Version A</th><th>Version B</th></tr></thead>"
                    f"<tbody>{rows_html}</tbody></table>"
                )

            allergens = data['allergens']
            allergen_items = []
            for key, title in (
                ('added_contains', 'Added Contains'),
                ('removed_contains', 'Removed Contains'),
                ('added_may_contain', 'Added May Contain'),
                ('removed_may_contain', 'Removed May Contain'),
            ):
                if allergens[key]:
                    allergen_items.append(f"<li><strong>{title}:</strong> {escape(', '.join(allergens[key]))}</li>")
            if allergen_items:
                parts.append(f"<h5>Allergen Changes</h5><ul>{''.join(allergen_items)}</ul>")

            if data['stages_changed']:
                parts.append(
                    "<h5>Process Stage Changes</h5>"
                    f"<p><strong>Version A:</strong> {escape(str(data['stages_a']))}<br/>"
                    f"<strong>Version B:</strong> {escape(str(data['stages_b']))}</p>"
                )

            line_changed = any(r['change_type'] != 'unchanged' for r in data['lines'])
            wizard.has_differences = bool(
                data['header'] or line_changed or data['stages_changed'] or allergen_items
            )
            wizard.summary_html = ''.join(parts) if parts else "<p>No header, stage, or allergen differences.</p>"


class FpRecipeCompareLine(models.TransientModel):
    _name = 'fp.recipe.compare.line'
    _description = 'Recipe Version Comparison Line'

    wizard_id = fields.Many2one('fp.recipe.compare.wizard', required=True, ondelete='cascade')
    product_id = fields.Many2one('product.product', string='Material', readonly=True)
    line_type = fields.Selection([('ingredient', 'Ingredient'), ('packaging', 'Packaging')], readonly=True)
    change_type = fields.Selection([
        ('unchanged', 'Unchanged'),
        ('added', 'Added'),
        ('removed', 'Removed'),
        ('modified', 'Modified'),
    ], string='Status', readonly=True)
    qty_a = fields.Float(string='Qty (A)', digits='Product Unit', readonly=True)
    uom_a_id = fields.Many2one('uom.uom', string='Unit (A)', readonly=True)
    qty_b = fields.Float(string='Qty (B)', digits='Product Unit', readonly=True)
    uom_b_id = fields.Many2one('uom.uom', string='Unit (B)', readonly=True)
    delta_qty = fields.Float(string='Delta Qty', digits='Product Unit', readonly=True)
    pct_a = fields.Float(string='% (A)', readonly=True)
    pct_b = fields.Float(string='% (B)', readonly=True)
    delta_pct = fields.Float(string='Delta %', readonly=True)
