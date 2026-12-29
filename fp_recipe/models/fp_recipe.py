# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import RedirectWarning, ValidationError


class FpRecipe(models.Model):
    """Master recipe record for a finished or semi-finished food product."""

    _name = 'fp.recipe'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'fp.audit.mixin']
    _description = 'Food Processing Recipe'
    _order = 'code, name, id'
    _rec_names_search = ['code', 'name']
    _check_company_auto = True
    _fp_audit_fields = ('name', 'code', 'product_tmpl_id', 'product_id', 'plant_id', 'active_version_id', 'active')

    name = fields.Char(
        compute='_compute_name', store=True, readonly=False, precompute=True, required=True, tracking=True,
        help="Taken from the product. The recipe code tells apart several recipes of one product.",
    )
    code = fields.Char(copy=False, readonly=True, default='New', index=True)
    product_tmpl_id = fields.Many2one(
        'product.template', string='Product', required=True, check_company=True, index=True,
        domain="[('fp_is_food', '=', True), ('fp_is_ingredient', '=', False)]", tracking=True,
    )
    product_id = fields.Many2one(
        'product.product', string='Product Variant', check_company=True,
        domain="[('product_tmpl_id', '=', product_tmpl_id)]",
        help="Optional specific variant. Leave blank to apply to the product template.",
    )
    plant_id = fields.Many2one(
        'stock.warehouse', string='Plant', check_company=True, index=True,
        help="Plant where this recipe applies. Leave blank for company-wide use.",
    )
    company_id = fields.Many2one(
        'res.company', required=True, index=True, default=lambda self: self.env.company,
    )
    version_ids = fields.One2many('fp.recipe.version', 'recipe_id', string='Versions')
    version_count = fields.Integer(compute='_compute_version_count')
    active_version_id = fields.Many2one(
        'fp.recipe.version', string='Active Version',
        compute='_compute_active_version_id', store=True, tracking=True,
    )
    allergen_ids = fields.Many2many(
        'fp.allergen', 'fp_recipe_allergen_rel', 'recipe_id', 'allergen_id',
        string='Contains Allergens', compute='_compute_allergens', store=True,
    )
    may_contain_allergen_ids = fields.Many2many(
        'fp.allergen', 'fp_recipe_may_contain_rel', 'recipe_id', 'allergen_id',
        string='May Contain Allergens', compute='_compute_allergens', store=True,
    )
    bom_id = fields.Many2one(
        'mrp.bom', related='active_version_id.bom_id', string='Active Bill of Materials',
    )
    active = fields.Boolean(default=True, tracking=True)
    notes = fields.Html(string='Notes')
    initial_formulation_mode = fields.Selection(
        [('quantity', 'By Quantity'), ('percentage', 'By Percentage')],
        string='Formulation Mode', default='quantity',
    )
    initial_batch_size = fields.Float(
        string='Initial Batch Size', digits='Product Unit',
        help="Leave empty to take the batch size from the ingredient total.",
    )
    initial_target_yield_pct = fields.Float(string='Initial Target Yield (%)', default=100.0)
    initial_instructions = fields.Html(string='Initial Instructions')
    draft_version_id = fields.Many2one(
        'fp.recipe.version', string='Current Draft Version', compute='_compute_draft_version',
    )

    @api.depends('product_tmpl_id')
    def _compute_name(self):
        for recipe in self:
            recipe.name = recipe.product_tmpl_id.name or recipe.name

    @api.depends('code', 'name')
    @api.depends_context('formatted_display_name')
    def _compute_display_name(self):
        for recipe in self:
            recipe.display_name = recipe.code or self.env._("New")
            if self.env.context.get('formatted_display_name') and recipe.name:
                # choices of a dropdown: the product name in grey after the code
                recipe.display_name += f"\t--{recipe.name}--"

    @api.onchange('product_tmpl_id')
    def _onchange_product_tmpl_id(self):
        if self.product_tmpl_id:
            if self.product_id and self.product_id.product_tmpl_id != self.product_tmpl_id:
                self.product_id = False
            if not self.active_version_id:
                self.allergen_ids = self.product_tmpl_id.fp_allergen_ids
                self.may_contain_allergen_ids = self.product_tmpl_id.fp_may_contain_allergen_ids
        else:
            if not self.active_version_id:
                self.allergen_ids = False
                self.may_contain_allergen_ids = False

    @api.constrains('product_tmpl_id', 'product_id')
    def _check_product_variant_match(self):
        for recipe in self:
            if recipe.product_id and recipe.product_id.product_tmpl_id != recipe.product_tmpl_id:
                raise ValidationError(self.env._("The selected variant does not belong to the selected product."))

    @api.depends('version_ids')
    def _compute_version_count(self):
        for recipe in self:
            recipe.version_count = len(recipe.version_ids)

    @api.depends('version_ids.state', 'version_ids.version_number')
    def _compute_active_version_id(self):
        for recipe in self:
            active = recipe.version_ids.filtered(lambda v: v.state == 'active').sorted(
                'version_number', reverse=True,
            )
            recipe.active_version_id = active[:1]

    @api.depends(
        'active_version_id',
        'active_version_id.allergen_ids',
        'active_version_id.may_contain_allergen_ids',
        'product_tmpl_id.fp_allergen_ids',
        'product_tmpl_id.fp_may_contain_allergen_ids',
    )
    def _compute_allergens(self):
        for recipe in self:
            if recipe.active_version_id:
                recipe.allergen_ids = recipe.active_version_id.allergen_ids
                recipe.may_contain_allergen_ids = recipe.active_version_id.may_contain_allergen_ids
            elif recipe.product_tmpl_id:
                recipe.allergen_ids = recipe.product_tmpl_id.fp_allergen_ids
                recipe.may_contain_allergen_ids = recipe.product_tmpl_id.fp_may_contain_allergen_ids
            else:
                recipe.allergen_ids = False
                recipe.may_contain_allergen_ids = False

    @api.depends('version_ids.state', 'version_ids.version_number')
    def _compute_draft_version(self):
        for recipe in self:
            drafts = recipe.version_ids.filtered(lambda v: v.state in ('draft', 'trial')).sorted(
                'version_number', reverse=True,
            )
            recipe.draft_version_id = drafts[:1]

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('code', 'New') == 'New':
                vals['code'] = self.env['ir.sequence'].next_by_code('fp.recipe') or 'New'
            if not vals.get('name') and vals.get('product_tmpl_id'):
                vals['name'] = self.env['product.template'].browse(vals['product_tmpl_id']).name
        recipes = super().create(vals_list)
        if self.env.context.get('fp_create_initial_version'):
            for recipe in recipes.filtered(lambda r: not r.version_ids):
                self.env['fp.recipe.version'].create({
                    'recipe_id': recipe.id,
                    'version_number': 1,
                    'formulation_mode': recipe.initial_formulation_mode or 'quantity',
                    **({'batch_size': recipe.initial_batch_size} if recipe.initial_batch_size else {}),
                    'uom_id': recipe.product_tmpl_id.uom_id.id,
                    'target_yield_pct': recipe.initial_target_yield_pct or 100.0,
                    'instructions': recipe.initial_instructions,
                })
        return recipes

    def action_open_draft_version(self):
        self.ensure_one()
        version = self.draft_version_id
        if not version:
            return False
        action = {
            'type': 'ir.actions.act_window',
            'name': self.env._("Draft Recipe Version"),
            'res_model': 'fp.recipe.version',
            'res_id': version.id,
            'view_mode': 'form',
            'views': [(False, 'form')],
        }
        if not version.line_ids.filtered(lambda line: line.line_type == 'ingredient'):
            # the button of the message opens the version: that is where the ingredients are added
            raise RedirectWarning(
                self.env._("Version %s has no ingredients. Add at least one ingredient to continue.", version.code),
                action, self.env._("Add Ingredients"),
            )
        return action

    def action_create_version(self):
        """Open an empty version form for this recipe. The version is created when the form is saved."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._("Create New Version"),
            'res_model': 'fp.recipe.version',
            'view_mode': 'form',
            'context': {'default_recipe_id': self.id},
        }

    def action_create_draft_version(self):
        self.ensure_one()
        source = self.active_version_id or self.version_ids.sorted('version_number', reverse=True)[:1]
        if source:
            version = source._copy_as_new_draft()
        else:
            version = self.env['fp.recipe.version'].create({
                'recipe_id': self.id,
                'version_number': 1,
                'uom_id': self.product_tmpl_id.uom_id.id,
            })
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._("Recipe Version"),
            'res_model': 'fp.recipe.version',
            'res_id': version.id,
            'view_mode': 'form',
        }

    def action_open_versions(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._("Recipe Versions"),
            'res_model': 'fp.recipe.version',
            'view_mode': 'list,form',
            'domain': [('recipe_id', '=', self.id)],
            'context': {'default_recipe_id': self.id},
        }

    def action_open_bom(self):
        self.ensure_one()
        if not self.bom_id:
            return False
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._("Bill of Materials"),
            'res_model': 'mrp.bom',
            'res_id': self.bom_id.id,
            'view_mode': 'form',
        }

    def action_open_compare(self):
        self.ensure_one()
        versions = self.version_ids.sorted('version_number')
        ctx = {'default_recipe_id': self.id}
        if len(versions) >= 2:
            ctx['default_version_a_id'] = versions[-2].id
            ctx['default_version_b_id'] = versions[-1].id
        elif len(versions) == 1:
            ctx['default_version_a_id'] = versions[0].id
            ctx['default_version_b_id'] = versions[0].id
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._("Compare Recipe Versions"),
            'res_model': 'fp.recipe.compare.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': ctx,
        }
