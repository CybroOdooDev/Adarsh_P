# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

from .fp_recipe_line import LOCKED_STATES


class FpRecipeSubstitute(models.Model):
    """Approved ingredient substitute with conversion ratio and allergen-change detection."""

    _name = 'fp.recipe.substitute'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'fp.audit.mixin']
    _description = 'Approved Ingredient Substitute'
    _order = 'version_id, line_id, id'
    _check_company_auto = True
    _fp_audit_fields = (
        'line_id', 'substitute_product_id', 'ratio', 'uom_id',
        'allergen_change', 'state', 'approved_by', 'approved_date', 'approval_reason',
    )
    _fp_audit_state_field = 'state'

    name = fields.Char(compute='_compute_name', store=True)
    line_id = fields.Many2one(
        'fp.recipe.line', string='Recipe Line', ondelete='cascade',
        domain="[('line_type', '=', 'ingredient')]", index=True,
    )
    version_id = fields.Many2one('fp.recipe.version', string='Recipe Version', index=True, ondelete='cascade')
    recipe_id = fields.Many2one(related='version_id.recipe_id', store=True, string='Recipe')
    company_id = fields.Many2one(related='version_id.company_id', store=True, index=True)
    original_product_id = fields.Many2one(
        'product.product', string='Original Ingredient', index=True,
        compute='_compute_original_product_id', store=True, readonly=False, precompute=True,
        help="Ingredient being substituted. Its recipe line is linked automatically on save.",
    )
    substitute_product_id = fields.Many2one(
        'product.product', string='Substitute Ingredient', required=True, check_company=True, tracking=True,
        domain=[('product_tmpl_id.fp_is_ingredient', '=', True)],
    )
    ratio = fields.Float(
        string='Substitution Ratio', default=1.0, required=True, digits=(16, 4), tracking=True,
        help="Quantity of substitute needed per 1 unit of the original ingredient.",
    )
    uom_id = fields.Many2one(
        'uom.uom', string='Unit', compute='_compute_uom_id', store=True, readonly=False, precompute=True,
    )
    allergen_change = fields.Boolean(
        string='Allergen Profile Changes', compute='_compute_allergen_diff', store=True,
    )
    added_allergen_ids = fields.Many2many(
        'fp.allergen', 'fp_sub_added_allergen_rel', 'sub_id', 'allergen_id',
        string='Added Allergens', compute='_compute_allergen_diff', store=True,
    )
    removed_allergen_ids = fields.Many2many(
        'fp.allergen', 'fp_sub_removed_allergen_rel', 'sub_id', 'allergen_id',
        string='Removed Allergens', compute='_compute_allergen_diff', store=True,
    )
    allergen_warning = fields.Text(
        string='Allergen Warning', compute='_compute_allergen_diff', store=True,
    )
    open_allergen_warning = fields.Boolean(
        compute='_compute_open_allergen_warning', store=True,
    )
    state = fields.Selection([
        ('pending', 'Pending R&D Approval'),
        ('approved', 'R&D Approved'),
        ('rejected', 'Rejected'),
    ], default='pending', required=True, readonly=True, tracking=True, index=True, copy=False)
    approved_by = fields.Many2one('res.users', string='Reviewed By', readonly=True, copy=False)
    approved_date = fields.Datetime(string='Reviewed On', readonly=True, copy=False)
    approval_reason = fields.Text(string='Approval / Rejection Reason', readonly=True, copy=False)
    active = fields.Boolean(default=True)
    approve_on_create = fields.Boolean(store=False)

    @api.onchange('approve_on_create')
    def _onchange_approve_on_create(self):
        if self.approve_on_create:
            self._assert_rnd_approver()
            self.state = 'approved'
            self.approved_by = self.env.user
            self.approved_date = fields.Datetime.now()
            self.approval_reason = self.env._("R&D approved by %s", self.env.user.name)

    @api.depends('line_id.product_id')
    def _compute_original_product_id(self):
        for sub in self:
            if sub.line_id:
                sub.original_product_id = sub.line_id.product_id

    @api.onchange('line_id')
    def _onchange_line_id(self):
        if self.line_id:
            self.original_product_id = self.line_id.product_id
            if self.line_id.version_id and not self.version_id:
                self.version_id = self.line_id.version_id

    @api.depends('original_product_id.name', 'line_id.product_id.name', 'substitute_product_id.name')
    def _compute_name(self):
        for sub in self:
            orig_prod = sub.original_product_id or sub.line_id.product_id
            orig = orig_prod.display_name or ''
            alt = sub.substitute_product_id.display_name or ''
            sub.name = f"{orig} -> {alt}" if orig or alt else self.env._("Substitute")

    @api.depends('substitute_product_id')
    def _compute_uom_id(self):
        for sub in self:
            if sub.substitute_product_id and not sub.uom_id:
                sub.uom_id = sub.substitute_product_id.uom_id

    @api.depends(
        'original_product_id.product_tmpl_id.fp_allergen_ids',
        'original_product_id.product_tmpl_id.fp_may_contain_allergen_ids',
        'line_id.product_id.product_tmpl_id.fp_allergen_ids',
        'line_id.product_id.product_tmpl_id.fp_may_contain_allergen_ids',
        'substitute_product_id.product_tmpl_id.fp_allergen_ids',
        'substitute_product_id.product_tmpl_id.fp_may_contain_allergen_ids',
    )
    def _compute_allergen_diff(self):
        for sub in self:
            orig_tmpl = (sub.original_product_id or sub.line_id.product_id).product_tmpl_id
            sub_tmpl = sub.substitute_product_id.product_tmpl_id
            orig_all = orig_tmpl.fp_allergen_ids | orig_tmpl.fp_may_contain_allergen_ids
            sub_all = sub_tmpl.fp_allergen_ids | sub_tmpl.fp_may_contain_allergen_ids
            added = sub_all - orig_all
            removed = orig_all - sub_all
            contains_diff = (orig_tmpl.fp_allergen_ids != sub_tmpl.fp_allergen_ids) or (
                orig_tmpl.fp_may_contain_allergen_ids != sub_tmpl.fp_may_contain_allergen_ids
            )
            sub.added_allergen_ids = added
            sub.removed_allergen_ids = removed
            sub.allergen_change = bool(added or removed or contains_diff)
            parts = []
            if added:
                parts.append(self.env._("Introduces allergen(s): %s", ', '.join(added.mapped('name'))))
            if removed:
                parts.append(self.env._("Removes allergen(s): %s", ', '.join(removed.mapped('name'))))
            if not parts and contains_diff:
                parts.append(self.env._("Changes Contains vs. May Contain allergen status."))
            sub.allergen_warning = '; '.join(parts) if parts else False

    @api.depends('active', 'allergen_change', 'state')
    def _compute_open_allergen_warning(self):
        for sub in self:
            sub.open_allergen_warning = bool(sub.active and sub.allergen_change and sub.state == 'pending')

    @api.constrains('substitute_product_id', 'line_id', 'original_product_id', 'ratio')
    def _check_substitute(self):
        for sub in self:
            if sub.ratio <= 0:
                raise ValidationError(self.env._("Substitution ratio must be positive."))
            if not sub.line_id and not sub.original_product_id:
                raise ValidationError(self.env._("Select an Original Ingredient."))
            if sub.line_id and sub.line_id.line_type != 'ingredient':
                raise ValidationError(self.env._("Substitutes can only be defined for ingredient lines."))
            if not sub.substitute_product_id.product_tmpl_id.fp_is_ingredient:
                raise ValidationError(self.env._(
                    "Substitute '%s' must carry the Ingredient flag.",
                    sub.substitute_product_id.display_name,
                ))
            orig = sub.original_product_id or sub.line_id.product_id
            if sub.substitute_product_id == orig:
                raise ValidationError(self.env._("A substitute cannot be the same product as the original ingredient."))

    def _check_editable(self):
        if self.env.context.get('fp_version_system_update') or self.env.context.get('install_mode'):
            return
        for sub in self:
            if sub.version_id.state in LOCKED_STATES:
                raise UserError(self.env._(
                    "Substitutes on %s version %s cannot be edited directly.",
                    sub.version_id.state, sub.version_id.display_name,
                ))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not vals.get('line_id') and vals.get('version_id') and vals.get('original_product_id'):
                version = self.env['fp.recipe.version'].browse(vals['version_id'])
                line = version.line_ids.filtered(
                    lambda l: l.line_type == 'ingredient' and l.product_id.id == vals['original_product_id']
                )[:1]
                if line:
                    vals['line_id'] = line.id
        if not self.env.context.get('fp_version_system_update') and not self.env.context.get('install_mode'):
            line_ids = {vals['line_id'] for vals in vals_list if vals.get('line_id')}
            for line in self.env['fp.recipe.line'].browse(line_ids):
                if line.version_id.state in LOCKED_STATES:
                    raise UserError(self.env._(
                        "Cannot add substitutes to locked version %s.", line.version_id.display_name,
                    ))
        for vals in vals_list:
            vals.pop('approve_on_create', None)
            if vals.get('state') == 'approved' and not self.env.context.get('fp_version_system_update') and not self.env.context.get('install_mode'):
                self._assert_rnd_approver()
                vals.setdefault('approved_by', self.env.user.id)
                vals.setdefault('approved_date', fields.Datetime.now())
                vals.setdefault('approval_reason', self.env._("R&D approved by %s", self.env.user.name))
            if vals.get('line_id'):
                line = self.env['fp.recipe.line'].browse(vals['line_id'])
                vals.setdefault('version_id', line.version_id.id)
                if not vals.get('original_product_id'):
                    vals['original_product_id'] = line.product_id.id
        return super().create(vals_list)

    def write(self, vals):
        self._check_editable()
        if 'original_product_id' in vals and 'line_id' not in vals:
            for sub in self:
                line = sub.version_id.line_ids.filtered(
                    lambda l: l.line_type == 'ingredient' and l.product_id.id == vals['original_product_id']
                )[:1]
                sub_vals = dict(vals, line_id=line.id) if line else vals
                sub._write_substitute(sub_vals)
            return True
        return self._write_substitute(vals)

    def _write_substitute(self, vals):
        reset_approval = bool(vals.keys() & {'substitute_product_id', 'ratio', 'uom_id', 'line_id', 'original_product_id'})
        if reset_approval and not self.env.context.get('fp_version_system_update'):
            vals = dict(vals, state='pending', approved_by=False, approved_date=False, approval_reason=False)
        return super().write(vals)

    def unlink(self):
        self._check_editable()
        return super().unlink()

    def can_use_on_order(self):
        self.ensure_one()
        return self.active and self.state == 'approved'

    def _assert_rnd_approver(self):
        if not self.env.su and not (
            self.env.user.has_group('fp_recipe.group_fp_rnd_manager')
            or self.env.user.has_group('fp_base.group_fp_qa_manager')
        ):
            raise UserError(self.env._("Only an R&D Manager can approve or reject ingredient substitutes."))

    def action_approve(self, reason=None):
        self._assert_rnd_approver()
        reason = reason or self.env.context.get('fp_reason') or False
        for sub in self:
            sub.with_context(fp_version_system_update=True, fp_reason=reason).write({
                'state': 'approved',
                'approved_by': self.env.user.id,
                'approved_date': fields.Datetime.now(),
                'approval_reason': reason,
            })
        versions = self.mapped('version_id').with_context(fp_version_system_update=True)
        versions.invalidate_recordset(['open_substitute_warning', 'substitute_count'])
        versions._compute_open_substitute_warning()
        # Return True instead of act_window_close so X2ManyFieldDialog doesn't trigger
        # a mid-patch child reload; the dialog button closes cleanly via close="1".
        return True

    def action_reject(self, reason=None):
        self._assert_rnd_approver()
        reason = reason or self.env.context.get('fp_reason')
        if not reason:
            raise UserError(self.env._("A reason is required to reject a substitute."))
        for sub in self:
            sub.with_context(fp_version_system_update=True, fp_reason=reason).write({
                'state': 'rejected',
                'approved_by': self.env.user.id,
                'approved_date': fields.Datetime.now(),
                'approval_reason': reason,
            })
        versions = self.mapped('version_id').with_context(fp_version_system_update=True)
        versions.invalidate_recordset(['open_substitute_warning', 'substitute_count'])
        versions._compute_open_substitute_warning()
        return True
