# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from markupsafe import escape

from odoo import Command, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

from .fp_recipe_line import LOCKED_STATES


class FpRecipeVersion(models.Model):
    """Versioned food recipe formulation with lifecycle, scaling, allergens, and BoM sync."""

    _name = 'fp.recipe.version'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'fp.audit.mixin']
    _description = 'Recipe Version'
    _order = 'recipe_id, version_number desc, id desc'
    _rec_names_search = ['code', 'name']
    _check_company_auto = True
    _fp_audit_fields = (
        'version_number', 'batch_size', 'uom_id', 'target_yield_pct', 'formulation_mode',
        'instructions', 'approved_by', 'approved_date', 'approval_reason',
        'activated_by', 'activated_date', 'activation_reason',
        'obsolete_by', 'obsolete_date', 'obsolete_reason', 'bom_id',
    )
    _fp_audit_state_field = 'state'

    code = fields.Char(string='Version Code', compute='_compute_code', store=True, readonly=True)
    name = fields.Char(compute='_compute_name', store=True)
    recipe_id = fields.Many2one(
        'fp.recipe', string='Recipe', required=True, ondelete='cascade', index=True,
    )
    product_tmpl_id = fields.Many2one(
        related='recipe_id.product_tmpl_id', store=True, index=True, string='Product',
    )
    product_id = fields.Many2one(
        related='recipe_id.product_id', store=True, string='Product Variant',
    )
    plant_id = fields.Many2one(
        related='recipe_id.plant_id', store=True, index=True, string='Plant',
    )
    company_id = fields.Many2one(
        related='recipe_id.company_id', store=True, index=True, string='Company',
    )
    version_number = fields.Integer(string='Version', required=True, default=1, copy=False)
    parent_version_id = fields.Many2one(
        'fp.recipe.version', string='Based On', readonly=True, copy=False, ondelete='set null',
    )
    state = fields.Selection([
        ('draft', 'Draft'),
        ('trial', 'R&D Trial'),
        ('qa_approved', 'R&D Approved'),
        ('active', 'Active'),
        ('obsolete', 'Obsolete'),
    ], default='draft', required=True, readonly=True, tracking=True, index=True, copy=False)
    formulation_mode = fields.Selection(
        [('quantity', 'By Quantity'), ('percentage', 'By Percentage')],
        string='Formulation Mode', default='quantity', required=True, tracking=True,
    )
    batch_size = fields.Float(
        string='Batch Size', default=1.0, digits='Product Unit', tracking=True, copy=True,
        help="Amount one batch produces (entered manually). For percentage recipes it is the base weight.", required=True
    )
    uom_id = fields.Many2one(
        'uom.uom', string='Unit', required=True,
        compute='_compute_uom_id', store=True, readonly=False, precompute=True,
    )
    target_yield_pct = fields.Float(
        string='Target Yield (%)', default=100.0, required=True, tracking=True,
        help="Expected output percentage relative to batch size.",
    )
    expected_output_qty = fields.Float(
        string='Expected Output', compute='_compute_totals', digits='Product Unit',
    )
    total_ingredient_pct = fields.Float(
        string='Total Ingredient (%)', compute='_compute_totals', digits=(16, 4),
    )
    total_ingredient_qty = fields.Float(
        string='Total Ingredient Qty', compute='_compute_totals', digits='Product Unit',
    )
    percentage_warning = fields.Boolean(compute='_compute_totals')
    percentage_warning_message = fields.Char(compute='_compute_totals')
    instructions = fields.Html(string='Preparation Instructions')

    # Trial fields
    trial_result = fields.Selection(
        [('pending', 'Pending'), ('passed', 'Passed'), ('failed', 'Failed')],
        string='Trial Result', default='pending', tracking=True, copy=False,
    )
    trial_actual_yield_pct = fields.Float(string='Actual Trial Yield (%)', copy=False)
    trial_sensory_notes = fields.Text(string='Trial Sensory Notes', copy=False)
    trial_deviations = fields.Text(string='Trial Deviations', copy=False)

    # Approval / activation / obsolescence metadata
    approved_by = fields.Many2one('res.users', string='Approved By', readonly=True, copy=False)
    approved_date = fields.Datetime(string='Approved On', readonly=True, copy=False)
    approval_reason = fields.Text(string='Approval Reason', readonly=True, copy=False)
    activated_by = fields.Many2one('res.users', string='Activated By', readonly=True, copy=False)
    activated_date = fields.Datetime(string='Activated On', readonly=True, copy=False)
    activation_reason = fields.Text(string='Activation Reason', readonly=True, copy=False)
    obsolete_by = fields.Many2one('res.users', string='Obsoleted By', readonly=True, copy=False)
    obsolete_date = fields.Datetime(string='Obsoleted On', readonly=True, copy=False)
    obsolete_reason = fields.Text(string='Obsolescence Reason', readonly=True, copy=False)

    # Lines, stages, allergens, substitutes
    line_ids = fields.One2many('fp.recipe.line', 'version_id', string='Recipe Lines', copy=True)
    stage_ids = fields.One2many(
        'mrp.routing.workcenter', 'fp_recipe_version_id', string='Process Stages', copy=False,
        context={'active_test': False},
        help="Process stages of the version: the operations of its own bill of materials.")
    substitute_ids = fields.One2many('fp.recipe.substitute', 'version_id', string='Substitutes')
    allergen_line_ids = fields.One2many(
        'fp.recipe.allergen', 'version_id', string='Allergen Roll-up', copy=False,
    )
    allergen_ids = fields.Many2many(
        'fp.allergen', 'fp_recipe_version_allergen_rel', 'version_id', 'allergen_id',
        string='Contains Allergens', compute='_compute_allergen_sets', store=True,
    )
    may_contain_allergen_ids = fields.Many2many(
        'fp.allergen', 'fp_recipe_version_may_contain_rel', 'version_id', 'allergen_id',
        string='May Contain Allergens', compute='_compute_allergen_sets', store=True,
    )
    allergen_preview_html = fields.Html(
        string='Allergen Roll-up (live)', compute='_compute_allergen_preview', sanitize=False,
        help="Declarations built from the ingredient lines on this form, so they update before saving.",
    )
    allergen_review_needed = fields.Boolean(
        string='Allergen Review Needed', default=False, copy=False, tracking=True,
        help="Set when an ingredient's allergen profile changes after this version was approved.",
    )
    open_substitute_warning = fields.Boolean(
        string='Open Substitute Allergen Warning', compute='_compute_open_substitute_warning', store=True,
    )
    substitute_count = fields.Integer(compute='_compute_open_substitute_warning', store=True)
    bom_id = fields.Many2one('mrp.bom', string='Bill of Materials', readonly=True, copy=False)
    is_locked = fields.Boolean(compute='_compute_is_locked')
    shelf_life_study_ids = fields.One2many('fp.shelf.life.study', 'version_id', string='Shelf-Life Studies')
    shelf_life_study_count = fields.Integer(compute='_compute_shelf_life')
    shelf_life_study_id = fields.Many2one(
        'fp.shelf.life.study', string='Approved Shelf-Life Study', compute='_compute_shelf_life',
        help="Approved study that sets the shelf life of this version. Real-time studies go before accelerated ones.",
    )
    shelf_life_days = fields.Integer(string='Approved Shelf Life (days)', compute='_compute_shelf_life')
    shelf_life_planned = fields.Boolean(
        compute='_compute_shelf_life_planned',
        help="A shelf-life study with its tests and test days exists for the current formula.",
    )

    _recipe_version_uniq = models.Constraint(
        'unique(recipe_id, version_number)',
        "Version number must be unique per recipe.",
    )

    @api.model
    def _next_version_number(self, recipe):
        if not recipe:
            return 1
        # Only count versions already saved. On an unsaved recipe the form holds the version
        # being created as a virtual sibling, which must not push the first number to 2.
        saved = recipe._origin.version_ids if recipe._origin else recipe.version_ids.filtered(
            lambda v: isinstance(v.id, int))
        return max(saved.mapped('version_number') or [0]) + 1

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        if 'version_number' in fields_list and res.get('recipe_id'):
            recipe = self.env['fp.recipe'].browse(res['recipe_id'])
            res['version_number'] = self._next_version_number(recipe)
        return res

    @api.onchange('recipe_id')
    def _onchange_recipe_id_version_number(self):
        if self.recipe_id:
            self.version_number = self._next_version_number(self.recipe_id)

    @api.depends('recipe_id.code', 'version_number')
    def _compute_code(self):
        for version in self:
            if version.recipe_id.code and version.version_number:
                version.code = f"{version.recipe_id.code}/V{version.version_number}"
            elif version.recipe_id.code:
                version.code = version.recipe_id.code
            else:
                version.code = self.env._("New")

    @api.depends('recipe_id.name', 'version_number')
    def _compute_name(self):
        for version in self:
            base = version.recipe_id.name or self.env._("Recipe")
            version.name = f"{base} v{version.version_number}"

    @api.depends('code', 'recipe_id.name')
    @api.depends_context('formatted_display_name')
    def _compute_display_name(self):
        for version in self:
            version.display_name = version.code or self.env._("New")
            if self.env.context.get('formatted_display_name') and version.recipe_id.name:
                # choices of a dropdown: the product name in grey after the code
                version.display_name += f"\t--{version.recipe_id.name}--"

    @api.depends('recipe_id.product_tmpl_id')
    def _compute_uom_id(self):
        for version in self:
            if not version.uom_id and version.recipe_id.product_tmpl_id:
                version.uom_id = version.recipe_id.product_tmpl_id.uom_id

    @api.depends('state')
    def _compute_is_locked(self):
        for version in self:
            version.is_locked = version.state in LOCKED_STATES

    @api.depends('shelf_life_study_ids.state', 'shelf_life_study_ids.formula_changed',
                 'shelf_life_study_ids.criterion_ids', 'shelf_life_study_ids.test_day_ids.day')
    def _compute_shelf_life_planned(self):
        for version in self:
            version.shelf_life_planned = any(
                study.state != 'rejected' and not study.formula_changed and study.criterion_ids
                and any(test_day.day > 0 for test_day in study.test_day_ids)
                for study in version.shelf_life_study_ids
            )

    @api.depends('shelf_life_study_ids.state', 'shelf_life_study_ids.approved_days',
                 'shelf_life_study_ids.formula_changed', 'shelf_life_study_ids.storage_class_id',
                 'product_tmpl_id.fp_storage_class_id')
    def _compute_shelf_life(self):
        for version in self:
            storage = version.product_tmpl_id.fp_storage_class_id
            # A result for another storage condition (frozen instead of chilled) must never set the expiry.
            usable = version.shelf_life_study_ids.filtered(
                lambda s: s.state == 'approved' and not s.formula_changed
                and (not storage or s.storage_class_id == storage)
            ).sorted(lambda s: (s.study_type == 'real_time', s.approved_date, s.id), reverse=True)
            version.shelf_life_study_count = len(version.shelf_life_study_ids)
            version.shelf_life_study_id = usable[:1]
            version.shelf_life_days = usable[:1].approved_days

    @api.depends('batch_size', 'target_yield_pct', 'formulation_mode',
                 'line_ids.line_type', 'line_ids.percentage', 'line_ids.quantity',
                 'company_id.fp_recipe_percentage_tolerance')
    def _compute_totals(self):
        for version in self:
            ingredients = version.line_ids.filtered(lambda l: l.line_type == 'ingredient')
            total_pct = sum(ingredients.mapped('percentage'))
            total_qty = sum(ingredients.mapped('quantity'))
            version.total_ingredient_pct = total_pct
            version.total_ingredient_qty = total_qty
            version.expected_output_qty = version.batch_size * ((version.target_yield_pct or 100.0) / 100.0)
            tolerance = version.company_id.fp_recipe_percentage_tolerance
            if version.formulation_mode == 'percentage' and ingredients and abs(total_pct - 100.0) > tolerance:
                version.percentage_warning = True
                version.percentage_warning_message = version._percentage_tolerance_message(total_pct, tolerance)
            else:
                version.percentage_warning = False
                version.percentage_warning_message = False

    def _percentage_tolerance_message(self, total_pct, tolerance):
        diff = 100.0 - total_pct
        low = 100.0 - tolerance
        high = 100.0 + tolerance
        if diff > 0:
            action = self.env._("add %(diff).2f%%", diff=diff)
        else:
            action = self.env._("reduce by %(diff).2f%%", diff=-diff)
        return self.env._(
            "Ingredient percentages currently add up to %(total).2f%%. "
            "Please %(action)s so the total is within the allowed range "
            "(%(low).2f%% to %(high).2f%%, tolerance ±%(tol).2f%%).",
            total=total_pct, action=action, low=low, high=high, tol=tolerance,
        )

    ingredient_product_ids = fields.Many2many(
        'product.product', compute='_compute_ingredient_product_ids', string='Ingredient Products',
    )

    @api.depends('line_ids.line_type', 'line_ids.product_id')
    def _compute_ingredient_product_ids(self):
        for version in self:
            version.ingredient_product_ids = version.line_ids.filtered(
                lambda l: l.line_type == 'ingredient'
            ).mapped('product_id')

    def _line_for_ingredient(self, product_id):
        self.ensure_one()
        line = self.line_ids.filtered(
            lambda l: l.line_type == 'ingredient' and product_id and l.product_id.id == product_id
        )[:1]
        if not line and product_id and self.id:
            line = self.env['fp.recipe.line'].search([
                ('version_id', '=', self.id),
                ('line_type', '=', 'ingredient'),
                ('product_id', '=', product_id),
            ], limit=1)
        if not line:
            product = self.env['product.product'].browse(product_id) if product_id else None
            raise UserError(self.env._(
                "%s is not an ingredient on this recipe version. Add it to the Ingredients tab, "
                "or choose another Original Ingredient.",
                product.display_name if product else self.env._("The Original Ingredient"),
            ))
        return line

    @staticmethod
    def _pop_pending_substitutes(vals):
        """Take out substitute commands that name an ingredient product instead of a recipe line.

        They are saved after the recipe lines, so a material added on the same save can be used.
        """
        pending = []
        commands = vals.get('substitute_ids')
        if not commands:
            return pending
        kept = []
        for cmd in commands:
            if (isinstance(cmd, (list, tuple)) and len(cmd) == 3 and cmd[0] in (0, 1)
                    and isinstance(cmd[2], dict) and 'original_product_id' in cmd[2] and 'line_id' not in cmd[2]):
                pending.append(cmd)
            else:
                kept.append(cmd)
        vals['substitute_ids'] = kept
        return pending

    def _apply_pending_substitutes(self, pending):
        self.ensure_one()
        if pending:
            Substitute = self.env['fp.recipe.substitute']
            for cmd in pending:
                sub_vals = dict(cmd[2])
                line = self._line_for_ingredient(sub_vals['original_product_id'])
                sub_vals['line_id'] = line.id
                if cmd[0] == 0:
                    Substitute.create(sub_vals)
                else:
                    Substitute.browse(cmd[1]).write(sub_vals)
        for sub in self.substitute_ids.filtered(lambda s: not s.line_id and s.original_product_id):
            sub.with_context(fp_version_system_update=True).line_id = self._line_for_ingredient(
                sub.original_product_id.id
            )

    def _allergen_preview_rows(self):
        """Return (declaration, allergen_id, products) tuples from the ingredient lines on this form."""
        self.ensure_one()
        applicable = self._get_applicable_allergen_ids()
        contains = {}  # allergen_id -> products
        may = {}
        for line in self.line_ids.filtered(lambda l: l.line_type == 'ingredient' and l.product_id):
            tmpl = line.product_id.product_tmpl_id
            for allergen in tmpl.fp_allergen_ids:
                if applicable is None or allergen.id in applicable:
                    contains[allergen.id] = contains.get(allergen.id, self.env['product.product']) | line.product_id
            for allergen in tmpl.fp_may_contain_allergen_ids:
                if applicable is None or allergen.id in applicable:
                    may[allergen.id] = may.get(allergen.id, self.env['product.product']) | line.product_id
        rows = [('contains', aid, prods) for aid, prods in contains.items()]
        rows += [('may_contain', aid, prods) for aid, prods in may.items() if aid not in contains]
        return rows

    @api.depends(
        'line_ids.line_type', 'line_ids.product_id',
        'line_ids.allergen_ids', 'line_ids.may_contain_allergen_ids',
        'line_ids.product_id.product_tmpl_id.fp_allergen_ids',
        'line_ids.product_id.product_tmpl_id.fp_may_contain_allergen_ids',
        'plant_id', 'company_id',
    )
    def _compute_allergen_preview(self):
        labels = {'contains': self.env._("Contains"), 'may_contain': self.env._("May Contain")}
        for version in self:
            rows = version._allergen_preview_rows()
            if not rows:
                version.allergen_preview_html = False
                continue
            allergens = self.env['fp.allergen'].browse([aid for _d, aid, _p in rows])
            names = {a.id: a.display_name for a in allergens}
            body = ''.join(
                f"<tr><td>{escape(labels[decl])}</td><td>{escape(names[aid])}</td>"
                f"<td>{escape(', '.join(prods.mapped('display_name')))}</td></tr>"
                for decl, aid, prods in rows
            )
            version.allergen_preview_html = (
                "<table class='table table-sm table-bordered'><thead><tr>"
                f"<th>Declaration</th><th>Allergen</th><th>Source Ingredients</th></tr></thead><tbody>{body}</tbody></table>"
            )

    @api.depends('allergen_line_ids.allergen_id', 'allergen_line_ids.declaration_type')
    def _compute_allergen_sets(self):
        for version in self:
            contains = version.allergen_line_ids.filtered(
                lambda a: a.declaration_type == 'contains'
            ).mapped('allergen_id')
            may_contain = version.allergen_line_ids.filtered(
                lambda a: a.declaration_type == 'may_contain'
            ).mapped('allergen_id') - contains
            version.allergen_ids = contains
            version.may_contain_allergen_ids = may_contain

    @api.onchange('line_ids')
    def _onchange_line_ids_allergen_preview(self):
        self._compute_ingredient_product_ids()
        self._compute_allergen_preview()
        self._compute_totals()

    @api.onchange('substitute_ids')
    def _onchange_substitute_ids_warning(self):
        self._compute_open_substitute_warning()

    @api.depends('substitute_ids.active', 'substitute_ids.allergen_change', 'substitute_ids.state')
    def _compute_open_substitute_warning(self):
        for version in self:
            subs = version.substitute_ids.filtered('active')
            version.substitute_count = len(subs)
            version.open_substitute_warning = any(
                sub.allergen_change and sub.state == 'pending' for sub in subs
            )

    @api.constrains('state', 'recipe_id', 'product_tmpl_id', 'product_id', 'plant_id', 'company_id')
    def _check_single_active_version(self):
        for version in self.filtered(lambda v: v.state == 'active'):
            duplicate = self.search([
                ('id', '!=', version.id),
                ('state', '=', 'active'),
                '|',
                ('recipe_id', '=', version.recipe_id.id),
                '&', ('product_tmpl_id', '=', version.product_tmpl_id.id),
                '&', ('product_id', '=', version.product_id.id if version.product_id else False),
                '&', ('plant_id', '=', version.plant_id.id if version.plant_id else False),
                ('company_id', '=', version.company_id.id),
            ], limit=1)
            if duplicate:
                raise ValidationError(self.env._(
                    "Only one version can be Active at a time (%s is already Active).",
                    duplicate.display_name,
                ))

    @api.constrains('batch_size', 'target_yield_pct')
    def _check_positive_batch_yield(self):
        for version in self:
            if version.batch_size <= 0:
                raise ValidationError(self.env._("Batch size must be greater than zero."))
            if version.target_yield_pct <= 0:
                raise ValidationError(self.env._("Target yield percentage must be positive."))

    @api.constrains('state', 'product_tmpl_id', 'product_id', 'plant_id', 'company_id')
    def _check_single_active_per_product_plant(self):
        for version in self.filtered(lambda v: v.state == 'active'):
            domain = [
                ('id', '!=', version.id),
                ('state', '=', 'active'),
                ('product_tmpl_id', '=', version.product_tmpl_id.id),
                ('product_id', '=', version.product_id.id if version.product_id else False),
                ('plant_id', '=', version.plant_id.id if version.plant_id else False),
                ('company_id', '=', version.company_id.id),
            ]
            if self.search_count(domain):
                raise ValidationError(self.env._(
                    "Only one Active recipe version is allowed per product and plant (%s).",
                    version.product_tmpl_id.display_name,
                ))

    @api.model_create_multi
    def create(self, vals_list):
        next_by_recipe = {}
        for vals in vals_list:
            recipe_id = vals.get('recipe_id')
            if recipe_id:
                recipe = self.env['fp.recipe'].browse(recipe_id)
                existing = set(recipe.version_ids.mapped('version_number'))
                if recipe_id not in next_by_recipe:
                    next_by_recipe[recipe_id] = max(existing or {0}) + 1
                if 'version_number' not in vals or vals['version_number'] in existing or vals['version_number'] < next_by_recipe[recipe_id]:
                    vals['version_number'] = next_by_recipe[recipe_id]
                    next_by_recipe[recipe_id] += 1
                else:
                    next_by_recipe[recipe_id] = max(next_by_recipe[recipe_id], vals['version_number'] + 1)
                if not vals.get('uom_id'):
                    vals['uom_id'] = recipe.product_tmpl_id.uom_id.id
        pendings = [self._pop_pending_substitutes(vals) for vals in vals_list]
        records = super().create(vals_list)
        for record, pending in zip(records, pendings):
            record._apply_pending_substitutes(pending)
        return records

    def write(self, vals):
        if not self.env.context.get('fp_version_system_update') and not self.env.context.get('install_mode'):
            if not self.env.su and not (
                self.env.user.has_group('fp_recipe.group_fp_rnd_user')
                or self.env.user.has_group('fp_base.group_fp_qa_manager')
            ):
                raise AccessError(self.env._("Only R&D Users, R&D Managers, or QA Managers can edit Draft or Trial versions."))
            for version in self:
                if version.state in LOCKED_STATES:
                    raise UserError(self.env._(
                        "Recipe version %s is %s and cannot be edited. Use 'New Version' to create a Draft copy.",
                        version.display_name, version.state,
                    ))
        pending = self._pop_pending_substitutes(vals)
        res = super().write(vals)
        self._apply_pending_substitutes(pending)
        if 'batch_size' in vals and not self.env.context.get('fp_version_system_update'):
            for version in self.filtered(lambda v: v.formulation_mode == 'percentage'):
                for line in version.line_ids.filtered(lambda l: l.line_type == 'ingredient'):
                    line.with_context(fp_version_system_update=True, fp_audit_skip=True).quantity = (
                        version.batch_size * (line.percentage / 100.0)
                    )
        return res

    @api.ondelete(at_uninstall=False)
    def _unlink_check_usage(self):
        for version in self:
            if version.state in ('qa_approved', 'active'):
                raise UserError(self.env._(
                    "Recipe version %s is %s and cannot be deleted. Make it Obsolete instead.",
                    version.display_name, version.state,
                ))
            if self.env['mrp.production'].sudo().search_count([('fp_recipe_version_id', '=', version.id)], limit=1):
                raise UserError(self.env._(
                    "Recipe version %s has been used on a manufacturing order and cannot be deleted. Make it Obsolete instead.",
                    version.display_name,
                ))

    def unlink(self):
        own_boms = self.bom_id.filtered(lambda b: b.fp_recipe_version_id in self and not b.active)
        self.stage_ids.with_context(fp_version_system_update=True).sudo().unlink()
        res = super().unlink()
        if own_boms:
            used = self.env['mrp.production'].sudo().search([('bom_id', 'in', own_boms.ids)]).bom_id
            (own_boms - used).sudo().with_context(fp_recipe_bom_sync=True).unlink()
        return res

    # -------------------------------------------------------------------------
    # LIFECYCLE WORKFLOW
    # -------------------------------------------------------------------------

    def _assert_rnd_user_or_qa(self):
        if not self.env.su and not (
            self.env.user.has_group('fp_recipe.group_fp_rnd_user')
            or self.env.user.has_group('fp_base.group_fp_qa_manager')
        ):
            raise UserError(self.env._("Only R&D Users, R&D Managers, or QA Managers can perform this action."))

    def _assert_rnd_or_qa(self):
        if not self.env.su and not (
            self.env.user.has_group('fp_recipe.group_fp_rnd_manager')
            or self.env.user.has_group('fp_base.group_fp_qa_manager')
        ):
            raise UserError(self.env._("Only R&D Managers or QA Managers can perform this action."))

    def _assert_rnd_manager(self):
        if not self.env.su and not self.env.user.has_group('fp_recipe.group_fp_rnd_manager'):
            raise UserError(self.env._("Only an R&D Manager can record the result of an R&D trial."))

    def _assert_qa_manager(self):
        if not self.env.su and not self.env.user.has_group('fp_base.group_fp_qa_manager'):
            raise UserError(self.env._("Only a QA Manager can approve, activate, or obsolete a recipe version."))

    def _validate_percentage_total(self):
        self.ensure_one()
        if self.formulation_mode != 'percentage':
            return
        ingredients = self.line_ids.filtered(lambda l: l.line_type == 'ingredient')
        if not ingredients:
            raise ValidationError(self.env._("A percentage recipe must have at least one ingredient line."))
        tolerance = self.company_id.fp_recipe_percentage_tolerance
        total_pct = sum(ingredients.mapped('percentage'))
        if abs(total_pct - 100.0) > tolerance:
            raise ValidationError(self._percentage_tolerance_message(total_pct, tolerance))

    def action_move_to_trial(self):
        self._assert_rnd_user_or_qa()
        for version in self:
            if version.state != 'draft':
                raise UserError(self.env._("Only Draft versions can move to R&D Trial."))
            if not version.line_ids.filtered(lambda l: l.line_type == 'ingredient'):
                raise ValidationError(self.env._("Add at least one ingredient line before moving to R&D Trial."))
            version._validate_percentage_total()
            version._check_shelf_life_planned()
            version._refresh_allergen_rollup()
            version.with_context(fp_version_system_update=True, fp_reason='Moved to R&D Trial').write({
                'state': 'trial',
                'trial_result': 'pending',
            })
        return True

    def action_record_trial_pass(self):
        self._assert_rnd_manager()
        for version in self:
            if version.state != 'trial':
                raise UserError(self.env._("Trial results can only be recorded on R&D Trial versions."))
            version.with_context(fp_version_system_update=True, fp_reason='Trial passed').write({
                'trial_result': 'passed',
            })
        return True

    def action_fail_trial(self, reason=None):
        self._assert_rnd_manager()
        reason = reason or self.env.context.get('fp_reason')
        if not reason:
            raise UserError(self.env._("A reason is required when marking a trial as failed."))
        for version in self:
            if version.state != 'trial':
                raise UserError(self.env._("Only R&D Trial versions can fail trial."))
            version.with_context(fp_version_system_update=True, fp_reason=reason).write({
                'trial_result': 'failed',
                'state': 'obsolete',
                'obsolete_by': self.env.user.id,
                'obsolete_date': fields.Datetime.now(),
                'obsolete_reason': reason,
            })
        return True

    def _resolve_signoff_reason(self, reason, default_reason, empty_error):
        """Resolve an optional sign-off reason, falling back to context or a default."""
        if reason is None:
            return self.env.context.get('fp_reason') or default_reason
        resolved = (reason or self.env.context.get('fp_reason') or '').strip()
        if not resolved:
            raise UserError(empty_error)
        return resolved

    def action_approve(self, reason=None):
        self._assert_rnd_or_qa()
        reason = self._resolve_signoff_reason(
            reason,
            self.env._("R&D approved by %s", self.env.user.name),
            self.env._("A reason is required to R&D-approve a recipe version."),
        )
        for version in self:
            if version.state not in ('draft', 'trial'):
                raise UserError(self.env._("Only Draft or R&D Trial versions can be R&D Approved."))
            if not version.line_ids.filtered(lambda l: l.line_type == 'ingredient'):
                raise ValidationError(self.env._("Cannot approve a recipe version with no ingredient lines."))
            version._check_shelf_life_approved()
            if version.batch_size <= 0:
                raise ValidationError(self.env._("Batch size must be greater than zero."))
            version._validate_percentage_total()
            version._refresh_allergen_rollup(write_to_product=False)
            self.env['fp.gate'].with_context(fp_reason=reason).enforce('sign_off', version)
            version.with_context(fp_version_system_update=True, fp_reason=reason).write({
                'state': 'qa_approved',
                'approved_by': self.env.user.id,
                'approved_date': fields.Datetime.now(),
                'approval_reason': reason,
                'allergen_review_needed': False,
            })
            version._write_allergens_to_product()
        return True

    def action_activate(self, reason=None):
        self._assert_rnd_or_qa()
        reason = self._resolve_signoff_reason(
            reason,
            self.env._("Activated by %s", self.env.user.name),
            self.env._("A reason is required to activate a recipe version."),
        )
        for version in self:
            if version.state != 'qa_approved':
                raise UserError(self.env._("Only R&D Approved versions can be set Active."))
            if version.batch_size <= 0:
                raise ValidationError(self.env._("Batch size must be greater than zero."))
            version._validate_percentage_total()
            if version.open_substitute_warning:
                raise UserError(self.env._(
                    "Recipe version %s has unapproved substitutes with allergen changes. Approve or reject them before activation.",
                    version.display_name,
                ))
            self.env['fp.gate'].with_context(fp_reason=reason).enforce('sign_off', version)

            # Supersede any currently Active version for the same recipe or product / variant / plant / company
            previous_active = self.search([
                ('id', '!=', version.id),
                ('state', '=', 'active'),
                '|',
                ('recipe_id', '=', version.recipe_id.id),
                '&', ('product_tmpl_id', '=', version.product_tmpl_id.id),
                '&', ('product_id', '=', version.product_id.id if version.product_id else False),
                '&', ('plant_id', '=', version.plant_id.id if version.plant_id else False),
                ('company_id', '=', version.company_id.id),
            ])
            superseded_reason = self.env._("Superseded by %(new)s: %(reason)s", new=version.display_name, reason=reason)
            for old in previous_active:
                old.with_context(fp_version_system_update=True, fp_reason=superseded_reason).write({
                    'state': 'obsolete',
                    'obsolete_by': self.env.user.id,
                    'obsolete_date': fields.Datetime.now(),
                    'obsolete_reason': superseded_reason,
                })
                if old.recipe_id != version.recipe_id:
                    old.recipe_id.invalidate_recordset(['active_version_id', 'bom_id'])

            version._refresh_allergen_rollup(write_to_product=True)
            version.with_context(fp_version_system_update=True, fp_reason=reason).write({
                'state': 'active',
                'activated_by': self.env.user.id,
                'activated_date': fields.Datetime.now(),
                'activation_reason': reason,
                'allergen_review_needed': False,
            })
            version.recipe_id.invalidate_recordset(['active_version_id', 'bom_id', 'allergen_ids', 'may_contain_allergen_ids'])
            version._sync_bom()
            version._apply_shelf_life_to_product()
            version.recipe_id.invalidate_recordset(['active_version_id', 'bom_id'])
        return {'type': 'ir.actions.client', 'tag': 'soft_reload'}

    def action_set_obsolete(self, reason=None):
        self._assert_qa_manager()
        reason = reason or self.env.context.get('fp_reason')
        if not reason:
            raise UserError(self.env._("A reason is required to mark a recipe version Obsolete."))
        for version in self:
            if version.state == 'obsolete':
                continue
            version.with_context(fp_version_system_update=True, fp_reason=reason).write({
                'state': 'obsolete',
                'obsolete_by': self.env.user.id,
                'obsolete_date': fields.Datetime.now(),
                'obsolete_reason': reason,
            })
            version.bom_id.filtered(lambda b: b.fp_recipe_version_id == version).sudo().with_context(
                fp_recipe_bom_sync=True).write({'active': False})
            version.recipe_id.invalidate_recordset(['active_version_id', 'bom_id', 'allergen_ids', 'may_contain_allergen_ids'])
        return True

    def action_set_draft(self):
        self._assert_rnd_or_qa()
        for version in self:
            if version.state == 'draft':
                continue
            version.with_context(fp_version_system_update=True, fp_reason='Reset to Draft').write({
                'state': 'draft',
                'trial_result': 'pending',
            })
            version.recipe_id.invalidate_recordset(['active_version_id', 'bom_id', 'allergen_ids', 'may_contain_allergen_ids'])
        return True

    @api.model
    def _sync_alert_and_kpi_groups(self):
        """Point existing noupdate alert/KPI records to fp_base.group_fp_qa_manager after role consolidation."""
        qa_group = self.env.ref('fp_base.group_fp_qa_manager', raise_if_not_found=False)
        if not qa_group:
            return
        for xmlid in (
            'fp_recipe.alert_ingredient_allergen_changed_qa',
            'fp_recipe.kpi_pending_substitutes',
            'fp_recipe.kpi_recipe_allergen_review',
        ):
            rec = self.env.ref(xmlid, raise_if_not_found=False)
            if rec and rec.group_id != qa_group:
                rec.sudo().group_id = qa_group.id

    def _copy_as_new_draft(self, reason=None):
        self.ensure_one()
        next_num = max(self.recipe_id.version_ids.mapped('version_number') or [0]) + 1
        new_version = self.with_context(fp_version_system_update=True).copy({
            'version_number': next_num,
            'parent_version_id': self.id,
            'state': 'draft',
            'trial_result': 'pending',
        })
        # Copy the stages onto the new version's own bill of materials and map the lines onto them
        stage_map = {}
        if self.stage_ids:
            new_bom = new_version._fp_ensure_bom()
            for old_stage in self.stage_ids.sorted(lambda s: (s.sequence, s.id)):
                stage_map[old_stage.id] = old_stage.with_context(fp_version_system_update=True).sudo().copy({
                    'bom_id': new_bom.id, 'fp_recipe_version_id': new_version.id,
                    'bom_product_template_attribute_value_ids': False,
                }).id
        for old_line, new_line in zip(self.line_ids.sorted('id'), new_version.line_ids.sorted('id')):
            if old_line.operation_id.id in stage_map:
                new_line.with_context(fp_version_system_update=True, fp_audit_skip=True).operation_id = stage_map[old_line.operation_id.id]
            for old_sub in old_line.substitute_ids.filtered('active'):
                self.env['fp.recipe.substitute'].with_context(fp_version_system_update=True).create({
                    'line_id': new_line.id,
                    'substitute_product_id': old_sub.substitute_product_id.id,
                    'ratio': old_sub.ratio,
                    'uom_id': old_sub.uom_id.id,
                    'state': 'pending',
                })
        new_version._refresh_allergen_rollup()
        if reason:
            new_version.message_post(body=self.env._("Created from %(parent)s: %(reason)s", parent=self.display_name, reason=reason))
        return new_version

    def action_new_version(self):
        self.ensure_one()
        self._assert_rnd_user_or_qa()
        new_version = self._copy_as_new_draft()
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._("Recipe Version"),
            'res_model': 'fp.recipe.version',
            'res_id': new_version.id,
            'view_mode': 'form',
        }

    # -------------------------------------------------------------------------
    # ALLERGEN ROLL-UP
    # -------------------------------------------------------------------------

    def _get_applicable_allergen_ids(self):
        self.ensure_one()
        if not self.company_id:
            return None
        profile = self.company_id._fp_get_profile(self.plant_id)
        if profile and profile.allergen_set_id:
            return set(profile.allergen_set_id.allergen_ids.ids)
        return None

    def _refresh_allergen_rollup(self, write_to_product=False):
        AllergenLine = self.env['fp.recipe.allergen'].sudo()
        for version in self:
            applicable = version._get_applicable_allergen_ids()
            contains_map = {}     # allergen_id -> (lines, products)
            may_contain_map = {}  # allergen_id -> (lines, products)

            for line in version.line_ids.filtered(lambda l: l.line_type == 'ingredient'):
                tmpl = line.product_id.product_tmpl_id
                for allergen in tmpl.fp_allergen_ids:
                    if applicable is not None and allergen.id not in applicable:
                        continue
                    entry = contains_map.setdefault(allergen.id, [self.env['fp.recipe.line'], self.env['product.product']])
                    entry[0] |= line
                    entry[1] |= line.product_id
                for allergen in tmpl.fp_may_contain_allergen_ids:
                    if applicable is not None and allergen.id not in applicable:
                        continue
                    entry = may_contain_map.setdefault(allergen.id, [self.env['fp.recipe.line'], self.env['product.product']])
                    entry[0] |= line
                    entry[1] |= line.product_id

            version.allergen_line_ids.sudo().unlink()
            vals_list = []
            for allergen_id, (lines, products) in contains_map.items():
                vals_list.append({
                    'version_id': version.id,
                    'allergen_id': allergen_id,
                    'declaration_type': 'contains',
                    'source_line_ids': [(6, 0, lines.ids)],
                    'source_product_ids': [(6, 0, products.ids)],
                })
            for allergen_id, (lines, products) in may_contain_map.items():
                if allergen_id in contains_map:
                    continue
                vals_list.append({
                    'version_id': version.id,
                    'allergen_id': allergen_id,
                    'declaration_type': 'may_contain',
                    'source_line_ids': [(6, 0, lines.ids)],
                    'source_product_ids': [(6, 0, products.ids)],
                })
            if vals_list:
                AllergenLine.create(vals_list)
            version.invalidate_recordset([
                'allergen_line_ids', 'allergen_ids', 'may_contain_allergen_ids', 'allergen_preview_html',
            ])
            if write_to_product:
                version._write_allergens_to_product()

    def _write_allergens_to_product(self):
        for version in self:
            version.product_tmpl_id.sudo().with_context(
                fp_reason=self.env._("Allergen roll-up from recipe version %s", version.display_name)
            ).write({
                'fp_allergen_ids': [(6, 0, version.allergen_ids.ids)],
                'fp_may_contain_allergen_ids': [(6, 0, version.may_contain_allergen_ids.ids)],
            })

    def action_compute_allergens(self):
        for version in self:
            if version.state in LOCKED_STATES:
                raise UserError(self.env._("Approved or Active versions keep their frozen allergen roll-up."))
            version._refresh_allergen_rollup(write_to_product=False)
        return True

    def action_clear_allergen_review(self):
        self._assert_qa_manager()
        for version in self:
            version.with_context(fp_version_system_update=True, fp_reason='QA allergen review completed').write({
                'allergen_review_needed': False,
            })
        return True

    # -------------------------------------------------------------------------
    # SHELF LIFE
    # -------------------------------------------------------------------------

    def _check_shelf_life_planned(self):
        """The samples come from the trial batch, so the study must be planned before the trial.

        Only checked when shelf-life studies are switched on in the settings.
        """
        self.ensure_one()
        if not self.env.user.has_group('fp_recipe.group_fp_recipe_shelf_life') or self.shelf_life_planned:
            return
        study = self.shelf_life_study_ids.filtered(lambda s: s.state != 'rejected' and not s.formula_changed)[:1]
        if study:
            missing = []
            if not study.criterion_ids:
                missing.append(self.env._("- Acceptance Criteria: what to test, such as taste or moisture"))
            if not any(test_day.day > 0 for test_day in study.test_day_ids):
                missing.append(self.env._("- Test Days: when to test, such as day 30"))
            raise UserError(self.env._(
                "Shelf-life study %(study)s is not complete.\n\nPlease add:\n%(missing)s",
                study=study.name, missing="\n".join(missing)))
        if self.shelf_life_study_ids:
            raise UserError(self.env._(
                "Please add a new shelf-life study.\n\n"
                "The old study cannot be used: it was rejected, or the recipe changed after it started."))
        raise UserError(self.env._(
            "Please add a shelf-life study first.\n\nGo to the Shelf Life tab and click New Shelf-Life Study."))

    def _check_shelf_life_approved(self):
        """A version is only approved with a proven shelf life.

        Only checked when shelf-life studies are switched on in the settings.
        """
        self.ensure_one()
        if not self.env.user.has_group('fp_recipe.group_fp_recipe_shelf_life') or self.shelf_life_days:
            return
        if self.shelf_life_study_ids.filtered(lambda s: s.state == 'approved' and not s.formula_changed):
            raise UserError(self.env._(
                "The approved shelf-life study does not match the storage condition of the product.\n\n"
                "Please add a study with the same storage condition."))
        raise UserError(self.env._(
            "The shelf life is not approved yet.\n\nPlease finish the shelf-life study and ask QA to approve it."))

    def _fp_formula_signature(self):
        """Text that changes when the formula, its packaging or its process stages change.

        Quantities are taken per unit of batch size, so scaling the whole recipe does not count as a change.
        """
        self.ensure_one()
        by_percentage = self.formulation_mode == 'percentage'
        parts = []
        for line in self.line_ids:
            if by_percentage and line.line_type == 'ingredient':
                amount = f"{line.percentage:.4f}%"
            else:
                amount = f"{line.quantity / (self.batch_size or 1.0):.4f} u{line.uom_id.id}"
            parts.append(f"{line.line_type}:{line.product_id.id}:{amount}")
        stages = [f"stage:{stage.name}" for stage in self.stage_ids.sorted('sequence')]
        return '\n'.join(sorted(parts) + stages)

    def _apply_shelf_life_to_product(self):
        """Set the expiry of the product from the approved shelf life of its Active recipe versions.

        New lots take their expiry date from it. A product made with several recipes (one per plant or
        variant) gets the shortest shelf life. A version without an approved study changes nothing.
        """
        for version in self:
            product = version.product_tmpl_id.sudo()
            if not version.shelf_life_days:
                if version.recipe_id.version_ids.shelf_life_study_ids:
                    version.message_post(body=self.env._(
                        "This version has no approved shelf-life study of its own. The product keeps its expiry of "
                        "%s days, which was not tested on this formula.", product.expiration_time))
                continue
            active_versions = self.sudo().search([
                ('product_tmpl_id', '=', product.id), ('state', '=', 'active'),
            ])
            days = min(active_versions.filtered('shelf_life_days').mapped('shelf_life_days'))
            tracked = product.tracking and product.tracking != 'none'
            vals = {'expiration_time': days}
            if tracked:
                vals['use_expiration_date'] = True
            if any(product[fname] != value for fname, value in vals.items()):
                product.write(vals)
                product.message_post(body=self.env._(
                    "Shelf life set to %(days)s days from recipe version %(version)s (study %(study)s). "
                    "It applies to new lots.",
                    days=days, version=version.display_name, study=version.shelf_life_study_id.name))
            if not tracked:
                version.message_post(body=self.env._(
                    "%s is not tracked by lots, so no expiry dates are set. Track it by lots to use the shelf life.",
                    product.display_name))

    def action_open_shelf_life_studies(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._("Shelf-Life Studies"),
            'res_model': 'fp.shelf.life.study',
            'view_mode': 'list,form',
            'domain': [('version_id', '=', self.id)],
            'context': {'default_version_id': self.id, 'create': self.state != 'obsolete'},
        }

    def action_new_shelf_life_study(self):
        """Open the form of a new study for this version."""
        return {
            **self.action_open_shelf_life_studies(),
            'name': self.env._("New Shelf-Life Study"),
            'view_mode': 'form',
            'views': [(False, 'form')],
        }

    # -------------------------------------------------------------------------
    # SCALING
    # -------------------------------------------------------------------------

    def scale_by_output(self, wanted_output, uom=None):
        """Scale all recipe lines to achieve ``wanted_output`` finished product."""
        self.ensure_one()
        if wanted_output <= 0:
            raise ValidationError(self.env._("Target output quantity must be positive."))
        if self.batch_size <= 0:
            raise ValidationError(self.env._("Batch size must be positive before scaling."))
        target_uom = uom or self.uom_id
        wanted_in_version_uom = target_uom._compute_quantity(wanted_output, self.uom_id, round=False)
        yield_ratio = (self.target_yield_pct or 100.0) / 100.0
        scale_factor = (wanted_in_version_uom / self.batch_size) / yield_ratio
        lines = []
        for line in self.line_ids:
            lines.append({
                'line_id': line.id,
                'product_id': line.product_id.id,
                'product_name': line.product_id.display_name,
                'line_type': line.line_type,
                'base_qty': line.quantity,
                'scaled_qty': line.uom_id.round(line.quantity * scale_factor),
                'uom_id': line.uom_id.id,
                'uom_name': line.uom_id.name,
                'is_limiting': False,
            })
        return {
            'mode': 'output',
            'scale_factor': scale_factor,
            'expected_output_qty': self.uom_id.round(wanted_in_version_uom),
            'product_uom_id': self.uom_id.id,
            'limiting_line_id': False,
            'limiting_product_id': False,
            'lines': lines,
        }

    def scale_by_ingredient(self, line_or_product, available_qty, uom=None):
        """Scale all recipe lines to the largest batch allowed by ``available_qty`` of an ingredient."""
        self.ensure_one()
        if available_qty <= 0:
            raise ValidationError(self.env._("Available ingredient quantity must be positive."))
        if isinstance(line_or_product, models.BaseModel) and line_or_product._name == 'fp.recipe.line':
            limiting_line = line_or_product
        else:
            product_id = line_or_product.id if isinstance(line_or_product, models.BaseModel) else line_or_product
            limiting_line = self.line_ids.filtered(
                lambda l: l.line_type == 'ingredient' and l.product_id.id == product_id
            )[:1]
        if not limiting_line or limiting_line.version_id != self:
            raise ValidationError(self.env._("The limiting ingredient must belong to this recipe version."))
        if limiting_line.quantity <= 0:
            raise ValidationError(self.env._("The limiting ingredient line has zero base quantity."))
        qty_uom = uom or limiting_line.uom_id
        available_in_line_uom = qty_uom._compute_quantity(available_qty, limiting_line.uom_id, round=False)
        scale_factor = available_in_line_uom / limiting_line.quantity
        yield_ratio = (self.target_yield_pct or 100.0) / 100.0
        expected_output = self.batch_size * yield_ratio * scale_factor
        lines = []
        for line in self.line_ids:
            lines.append({
                'line_id': line.id,
                'product_id': line.product_id.id,
                'product_name': line.product_id.display_name,
                'line_type': line.line_type,
                'base_qty': line.quantity,
                'scaled_qty': line.uom_id.round(line.quantity * scale_factor),
                'uom_id': line.uom_id.id,
                'uom_name': line.uom_id.name,
                'is_limiting': line.id == limiting_line.id,
            })
        return {
            'mode': 'ingredient',
            'scale_factor': scale_factor,
            'expected_output_qty': self.uom_id.round(expected_output),
            'product_uom_id': self.uom_id.id,
            'limiting_line_id': limiting_line.id,
            'limiting_product_id': limiting_line.product_id.id,
            'lines': lines,
        }

    # -------------------------------------------------------------------------
    # VERSION COMPARISON
    # -------------------------------------------------------------------------

    def get_comparison_data(self, other_version):
        """Return structured diff between ``self`` (version A) and ``other_version`` (version B)."""
        self.ensure_one()
        other_version.ensure_one()

        header_changes = []
        for fname, label in (
            ('batch_size', self.env._("Batch Size")),
            ('target_yield_pct', self.env._("Target Yield (%)")),
            ('formulation_mode', self.env._("Formulation Mode")),
            ('uom_id', self.env._("Unit")),
            ('shelf_life_days', self.env._("Approved Shelf Life (days)")),
            ('state', self.env._("State")),
        ):
            val_a = self._fp_audit_format(fname)
            val_b = other_version._fp_audit_format(fname)
            if val_a != val_b:
                header_changes.append({'field': fname, 'label': label, 'a': val_a, 'b': val_b})

        # Line diffs keyed by (line_type, product_id)
        map_a = {}
        for line in self.line_ids:
            key = (line.line_type, line.product_id.id)
            if key not in map_a:
                map_a[key] = {'product': line.product_id, 'line_type': line.line_type, 'qty': 0.0, 'pct': 0.0, 'uom': line.uom_id}
            map_a[key]['qty'] += line.quantity
            map_a[key]['pct'] += line.percentage

        map_b = {}
        for line in other_version.line_ids:
            key = (line.line_type, line.product_id.id)
            if key not in map_b:
                map_b[key] = {'product': line.product_id, 'line_type': line.line_type, 'qty': 0.0, 'pct': 0.0, 'uom': line.uom_id}
            map_b[key]['qty'] += line.quantity
            map_b[key]['pct'] += line.percentage

        line_diffs = []
        for key in sorted(set(map_a) | set(map_b), key=lambda k: (k[0], k[1])):
            a = map_a.get(key)
            b = map_b.get(key)
            if a and not b:
                change = 'removed'
            elif b and not a:
                change = 'added'
            elif abs(a['qty'] - b['qty']) > 1e-6 or abs(a['pct'] - b['pct']) > 1e-6 or a['uom'] != b['uom']:
                change = 'modified'
            else:
                change = 'unchanged'
            product = (a or b)['product']
            line_diffs.append({
                'product_id': product.id,
                'product_name': product.display_name,
                'line_type': key[0],
                'change_type': change,
                'qty_a': a['qty'] if a else 0.0,
                'qty_b': b['qty'] if b else 0.0,
                'pct_a': a['pct'] if a else 0.0,
                'pct_b': b['pct'] if b else 0.0,
                'uom_a': a['uom'].id if a else False,
                'uom_b': b['uom'].id if b else False,
                'delta_qty': (b['qty'] if b else 0.0) - (a['qty'] if a else 0.0),
                'delta_pct': (b['pct'] if b else 0.0) - (a['pct'] if a else 0.0),
            })

        def stage_rows(version):
            return [(s.sequence, s.name, s.time_cycle_manual, s.fp_target_yield_pct)
                    for s in version.stage_ids.sorted(lambda s: (s.sequence, s.id))]
        stages_a = stage_rows(self)
        stages_b = stage_rows(other_version)

        allergen_diff = {
            'added_contains': (other_version.allergen_ids - self.allergen_ids).mapped('name'),
            'removed_contains': (self.allergen_ids - other_version.allergen_ids).mapped('name'),
            'added_may_contain': (other_version.may_contain_allergen_ids - self.may_contain_allergen_ids).mapped('name'),
            'removed_may_contain': (self.may_contain_allergen_ids - other_version.may_contain_allergen_ids).mapped('name'),
        }

        return {
            'header': header_changes,
            'lines': line_diffs,
            'stages_changed': stages_a != stages_b,
            'stages_a': stages_a,
            'stages_b': stages_b,
            'allergens': allergen_diff,
        }

    # -------------------------------------------------------------------------
    # BILL OF MATERIALS GENERATION & SYNC
    # -------------------------------------------------------------------------

    def _fp_bom_header_vals(self):
        self.ensure_one()
        return {
            'product_tmpl_id': self.product_tmpl_id.id,
            'product_id': self.product_id.id if self.product_id else False,
            'product_qty': self.batch_size * ((self.target_yield_pct or 100.0) / 100.0) or 1.0,
            'product_uom_id': self.uom_id.id,
            'code': f"{self.recipe_id.code} v{self.version_number}",
            'type': 'normal',
            'company_id': self.company_id.id,
            'fp_recipe_id': self.recipe_id.id,
            'fp_recipe_version_id': self.id,
        }

    def _fp_ensure_bom(self, active=None):
        """The version's own bill of materials, which holds its process stages as operations. It is created
        archived and becomes active when the version is activated (see _sync_bom)."""
        self.ensure_one()
        bom = self.bom_id
        if bom and bom.fp_recipe_version_id == self:
            return bom
        vals = self._fp_bom_header_vals()
        vals['active'] = bool(active)
        bom = self.env['mrp.bom'].sudo().with_context(fp_recipe_bom_sync=True).create(vals)
        self.sudo().with_context(fp_version_system_update=True, fp_audit_skip=True).bom_id = bom.id
        return bom

    def _sync_bom(self):
        """Fill the version's own bill of materials with its lines, activate it and archive the bills of
        materials of the recipe's other versions. The operations are the version's stages and stay as they are."""
        for version in self:
            bom = version._fp_ensure_bom().with_context(fp_recipe_bom_sync=True, active_test=False)

            target_bom_qty = version.batch_size * ((version.target_yield_pct or 100.0) / 100.0)
            manual_diff_notes = []
            if bom.fp_manually_edited:
                old_lines = {
                    (bl.product_id.display_name, bl.product_qty, bl.product_uom_id.name)
                    for bl in bom.bom_line_ids
                }
                new_lines = {
                    (rl.product_id.display_name, rl.quantity, rl.uom_id.name)
                    for rl in version.line_ids
                }
                if old_lines != new_lines:
                    manual_diff_notes.append(self.env._(
                        "Overwrote manual BoM edits. Previous lines: %(old)s -> Recipe lines: %(new)s",
                        old=sorted(old_lines), new=sorted(new_lines),
                    ))
                else:
                    manual_diff_notes.append(self.env._("Overwrote manual BoM edits during recipe sync."))

            bom_vals = dict(version._fp_bom_header_vals(), product_qty=target_bom_qty, active=True,
                            fp_last_sync_date=fields.Datetime.now(), fp_manually_edited=False)
            bom.bom_line_ids.sudo().with_context(fp_recipe_bom_sync=True).unlink()
            bom.sudo().write(bom_vals)
            # bills of materials of versions that are no longer active (superseded, other recipe) are archived
            others = self.env['mrp.bom'].sudo().search([
                ('id', '!=', bom.id), ('active', '=', True), ('fp_recipe_version_id', '!=', False),
                ('fp_recipe_version_id.state', '!=', 'active'),
                '|', ('fp_recipe_id', '=', version.recipe_id.id), ('product_tmpl_id', '=', version.product_tmpl_id.id),
            ])
            others.with_context(fp_recipe_bom_sync=True).write({'active': False})

            # Create component lines (ingredients + packaging; substitutes stay on fp_recipe_line, NOT extra BoM lines)
            for line in version.line_ids.sorted(lambda l: (l.line_type, l.sequence, l.id)):
                self.env['mrp.bom.line'].sudo().with_context(fp_recipe_bom_sync=True).create({
                    'bom_id': bom.id,
                    'product_id': line.product_id.id,
                    'product_qty': line.quantity,
                    'product_uom_id': line.uom_id.id,
                    'sequence': line.sequence,
                    'operation_id': line.operation_id.id if line.operation_id.bom_id == bom else False,
                    'fp_recipe_line_id': line.id,
                })

            if manual_diff_notes:
                note = '\n'.join(manual_diff_notes)
                bom.message_post(body=note)
                self.env['fp.audit.log'].sudo().create({
                    'kind': 'change',
                    'res_model': 'mrp.bom',
                    'res_id': bom.id,
                    'record_name': bom.display_name,
                    'field_name': 'bom_line_ids',
                    'old_value': 'Manual edit',
                    'new_value': version.display_name,
                    'reason': note,
                    'user_id': self.env.user.id,
                    'company_id': version.company_id.id,
                })
        return True

    def action_sync_bom(self):
        if not self.env.su and not (
            self.env.user.has_group('fp_base.group_fp_qa_manager')
            or self.env.user.has_group('mrp.group_mrp_manager')
        ):
            raise UserError(self.env._("Only a QA Manager or Production Manager can synchronize the BoM."))
        for version in self:
            if version.state != 'active':
                raise UserError(self.env._("Only Active recipe versions can be synchronized to a BoM."))
        return self._sync_bom()

    # -------------------------------------------------------------------------
    # UI ACTION HELPERS
    # -------------------------------------------------------------------------

    def action_open_scale_wizard(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._("Scale Recipe"),
            'res_model': 'fp.recipe.scale.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_version_id': self.id,
                'default_wanted_output_qty': self.expected_output_qty or self.batch_size,
                'default_output_uom_id': self.uom_id.id,
            },
        }

    def action_compare_with_previous(self):
        self.ensure_one()
        other = self.parent_version_id
        if not other:
            previous = self.recipe_id.version_ids.filtered(
                lambda v: v.version_number < self.version_number
            ).sorted('version_number', reverse=True)
            other = previous[:1] or self
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._("Compare Recipe Versions"),
            'res_model': 'fp.recipe.compare.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_recipe_id': self.recipe_id.id,
                'default_version_a_id': other.id,
                'default_version_b_id': self.id,
            },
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
