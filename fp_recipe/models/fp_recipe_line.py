# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError


LOCKED_STATES = ('qa_approved', 'active', 'obsolete')


class FpRecipeLine(models.Model):
    """Ingredient or packaging line belonging to a recipe version."""

    _name = 'fp.recipe.line'
    _inherit = ['fp.audit.mixin']
    _description = 'Recipe Line'
    _order = 'line_type, sequence, id'
    _rec_names_search = ['product_id']
    _check_company_auto = True
    _fp_audit_fields = ('line_type', 'product_id', 'percentage', 'quantity', 'uom_id', 'tolerance_pct', 'operation_id')

    version_id = fields.Many2one(
        'fp.recipe.version', string='Recipe Version', ondelete='cascade', index=True,
    )
    company_id = fields.Many2one(related='version_id.company_id', store=True, index=True)
    sequence = fields.Integer(default=10)
    line_type = fields.Selection(
        [('ingredient', 'Ingredient'), ('packaging', 'Packaging')],
        default='ingredient', required=True,
    )
    product_id = fields.Many2one(
        'product.product', string='Material', required=True, check_company=True, index=True,
        domain=[('product_tmpl_id.fp_is_ingredient', '=', True)],
    )
    fp_is_ingredient = fields.Boolean(related='product_id.product_tmpl_id.fp_is_ingredient')
    formulation_mode = fields.Selection(related='version_id.formulation_mode')
    percentage = fields.Float(string='Percentage (%)', digits=(16, 4), default=0.0)
    quantity = fields.Float(string='Quantity', digits='Product Unit', required=True, default=0.0)
    uom_id = fields.Many2one(
        'uom.uom', string='Unit', required=True,
        compute='_compute_uom_id', store=True, readonly=False, precompute=True,
    )
    tolerance_pct = fields.Float(
        string='Weigh Tolerance (%)', default=0.0,
        help="Allowed percentage variance during weigh-up.",
    )
    operation_id = fields.Many2one(
        'mrp.routing.workcenter', string='Process Stage', ondelete='set null',
        domain="[('fp_recipe_version_id', '=', version_id)]",
        help="Stage (operation of the version's bill of materials) that consumes this line.",
    )
    substitute_ids = fields.One2many('fp.recipe.substitute', 'line_id', string='Substitutes', copy=True)
    allergen_ids = fields.Many2many(
        related='product_id.product_tmpl_id.fp_allergen_ids', string='Contains',
    )
    may_contain_allergen_ids = fields.Many2many(
        related='product_id.product_tmpl_id.fp_may_contain_allergen_ids', string='May Contain',
    )
    notes = fields.Char()

    @api.depends('product_id')
    def _compute_uom_id(self):
        for line in self:
            if line.product_id and not line.uom_id:
                line.uom_id = line.product_id.uom_id

    @api.onchange('product_id')
    def _onchange_product_id(self):
        if self.product_id:
            self.uom_id = self.product_id.uom_id
            # the quantity of an ingredient of a percentage recipe comes from its percentage
            by_percentage = self.line_type == 'ingredient' and self.version_id.formulation_mode == 'percentage'
            if not self.quantity and not by_percentage:
                self.quantity = 1.0

    @api.onchange('percentage', 'line_type')
    def _onchange_percentage(self):
        for line in self:
            if line.line_type == 'ingredient' and line.version_id.formulation_mode == 'percentage' and line.version_id.batch_size:
                line.quantity = line.version_id.batch_size * (line.percentage / 100.0)

    @api.onchange('quantity')
    def _onchange_quantity(self):
        for line in self:
            if line.line_type == 'ingredient' and line.version_id.formulation_mode == 'percentage' and line.version_id.batch_size:
                line.percentage = (line.quantity / line.version_id.batch_size) * 100.0

    @api.depends('product_id')
    def _compute_display_name(self):
        # Show the material name instead of "fp.recipe.line,<id>" in dropdowns and breadcrumbs.
        for line in self:
            line.display_name = line.product_id.display_name or self.env._("New line")

    def action_open_product(self):
        """Open the material's product form (also usable on locked versions)."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': self.product_id.display_name,
            'res_model': 'product.template',
            'res_id': self.product_id.product_tmpl_id.id,
            'view_mode': 'form',
            'views': [(False, 'form')],
            'target': 'current',
        }

    @api.constrains('line_type', 'product_id')
    def _check_ingredient_flag(self):
        for line in self:
            if line.line_type == 'ingredient' and not line.product_id.product_tmpl_id.fp_is_ingredient:
                raise ValidationError(self.env._(
                    "Product '%s' cannot be added as a recipe ingredient because the Ingredient flag is not set.",
                    line.product_id.display_name,
                ))

    @api.constrains('quantity', 'percentage', 'tolerance_pct')
    def _check_non_negative(self):
        for line in self:
            if line.quantity < 0:
                raise ValidationError(self.env._("Recipe line quantity cannot be negative."))
            if line.percentage < 0:
                raise ValidationError(self.env._("Recipe line percentage cannot be negative."))
            if line.tolerance_pct < 0:
                raise ValidationError(self.env._("Recipe line tolerance cannot be negative."))

    def _check_version_editable(self, versions):
        if self.env.context.get('fp_version_system_update') or self.env.context.get('install_mode'):
            return
        for version in versions:
            if version.state in LOCKED_STATES:
                raise UserError(self.env._(
                    "Recipe version %s is %s and cannot be edited. Create a New Version instead.",
                    version.display_name, version.state,
                ))

    def _sync_percentage_quantities(self):
        for line in self:
            if (line.line_type == 'ingredient' and line.version_id.formulation_mode == 'percentage'
                    and line.version_id.batch_size and line.percentage and not line.quantity):
                line.with_context(fp_version_system_update=True, fp_audit_skip=True).quantity = (
                    line.version_id.batch_size * (line.percentage / 100.0)
                )

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.context.get('fp_version_system_update') and not self.env.context.get('install_mode'):
            version_ids = {vals['version_id'] for vals in vals_list if vals.get('version_id')}
            self._check_version_editable(self.env['fp.recipe.version'].browse(version_ids))
        for vals in vals_list:
            if vals.get('line_type', 'ingredient') == 'ingredient' and vals.get('version_id'):
                version = self.env['fp.recipe.version'].browse(vals['version_id'])
                if version.formulation_mode == 'percentage' and version.batch_size:
                    if vals.get('percentage') and not vals.get('quantity'):
                        vals['quantity'] = version.batch_size * (vals['percentage'] / 100.0)
                    elif vals.get('quantity') and not vals.get('percentage'):
                        vals['percentage'] = (vals['quantity'] / version.batch_size) * 100.0
        lines = super().create(vals_list)
        if not self.env.context.get('fp_version_system_update'):
            lines.mapped('version_id').filtered(lambda v: v.state in ('draft', 'trial'))._refresh_allergen_rollup()
        return lines

    def write(self, vals):
        self._check_version_editable(self.mapped('version_id'))
        res = super().write(vals)
        if 'percentage' in vals and 'quantity' not in vals:
            for line in self.filtered(
                lambda l: l.line_type == 'ingredient' and l.version_id.formulation_mode == 'percentage' and l.version_id.batch_size
            ):
                super(FpRecipeLine, line).write({'quantity': line.version_id.batch_size * (line.percentage / 100.0)})
        if not self.env.context.get('fp_version_system_update') and vals.keys() & {'product_id', 'line_type'}:
            self.mapped('version_id').filtered(lambda v: v.state in ('draft', 'trial'))._refresh_allergen_rollup()
        return res

    def unlink(self):
        versions = self.mapped('version_id')
        self._check_version_editable(versions)
        res = super().unlink()
        if not self.env.context.get('fp_version_system_update'):
            versions.exists().filtered(lambda v: v.state in ('draft', 'trial'))._refresh_allergen_rollup()
        return res
