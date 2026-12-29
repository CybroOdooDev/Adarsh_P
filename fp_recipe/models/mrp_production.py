# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import Command, api, fields, models
from odoo.exceptions import UserError, ValidationError


class MrpProduction(models.Model):
    _inherit = 'mrp.production'

    fp_recipe_id = fields.Many2one('fp.recipe', string='Recipe', copy=True)
    fp_recipe_version_id = fields.Many2one(
        'fp.recipe.version', string='Recipe Version', copy=True,
        help="Recipe version used when this order was created. Confirmed/running orders keep their version even if later made obsolete.",
    )
    fp_is_trial = fields.Boolean(
        string='R&D Trial Order',
        compute='_compute_fp_is_trial', store=True, readonly=False, precompute=True,
        help="Automatically enabled for R&D Trial recipe versions. Output lots are marked R&D Trial as non-saleable.",
    )
    fp_allergen_ids = fields.Many2many(
        'fp.allergen', related='fp_recipe_version_id.allergen_ids', string='Contains Allergens',
    )
    fp_may_contain_allergen_ids = fields.Many2many(
        'fp.allergen', related='fp_recipe_version_id.may_contain_allergen_ids', string='May Contain Allergens',
    )
    fp_allowed_substitute_ids = fields.Many2many(
        'fp.recipe.substitute', string='Approved Substitutes',
        compute='_compute_fp_allowed_substitutes',
    )
    fp_previous_product_id = fields.Many2one(
        'product.template', string='Previous Product on Line',
        domain="[('fp_is_food', '=', True)]",
        help="Optional previous product run on the line to check allergen changeover cleaning requirements.",
    )
    fp_changeover_required = fields.Boolean(
        string='Allergen Cleaning Required', compute='_compute_fp_changeover_info',
    )
    fp_changeover_note = fields.Text(
        string='Allergen Changeover Guidance', compute='_compute_fp_changeover_info',
    )

    @api.depends('fp_recipe_version_id.substitute_ids.state', 'fp_recipe_version_id.substitute_ids.active')
    def _compute_fp_allowed_substitutes(self):
        for mo in self:
            mo.fp_allowed_substitute_ids = mo.fp_recipe_version_id.substitute_ids.filtered(
                lambda s: s.active and s.state == 'approved'
            )

    @api.depends('fp_previous_product_id', 'product_tmpl_id', 'fp_recipe_version_id', 'company_id')
    def _compute_fp_changeover_info(self):
        Changeover = self.env['fp.allergen.changeover']
        for mo in self:
            if mo.fp_previous_product_id and (mo.fp_recipe_version_id or mo.product_tmpl_id):
                target = mo.fp_recipe_version_id or mo.product_tmpl_id
                info = Changeover.check_changeover(mo.fp_previous_product_id, target, company=mo.company_id)
                mo.fp_changeover_required = info['cleaning_verification_required']
                mo.fp_changeover_note = info['instructions'] or (
                    self.env._("Cleaning level: %s", info['cleaning_level'])
                )
            else:
                mo.fp_changeover_required = False
                mo.fp_changeover_note = False

    @api.depends('fp_recipe_version_id', 'fp_recipe_version_id.state')
    def _compute_fp_is_trial(self):
        for mo in self:
            mo.fp_is_trial = bool(mo.fp_recipe_version_id and mo.fp_recipe_version_id.state == 'trial')

    @api.onchange('product_id')
    def _onchange_product_id_fp_recipe(self):
        if self.product_id and self.fp_recipe_id:
            if self.fp_recipe_id.product_tmpl_id != self.product_id.product_tmpl_id or (
                self.fp_recipe_id.product_id and self.fp_recipe_id.product_id != self.product_id
            ):
                self.fp_recipe_id = False
                self.fp_recipe_version_id = False

    @api.onchange('bom_id')
    def _onchange_bom_id_fp_recipe(self):
        if self.bom_id and self.bom_id.fp_recipe_version_id:
            self.fp_recipe_id = self.bom_id.fp_recipe_id
            self.fp_recipe_version_id = self.bom_id.fp_recipe_version_id

    @api.onchange('fp_recipe_id')
    def _onchange_fp_recipe_id(self):
        if self.fp_recipe_id:
            ver = self.fp_recipe_id.active_version_id
            if not ver:
                ver = self.fp_recipe_id.version_ids.filtered(lambda v: v.state == 'trial')[:1]
            self.fp_recipe_version_id = ver
        else:
            self.fp_recipe_version_id = False

    @api.onchange('fp_recipe_version_id')
    def _onchange_fp_recipe_version_id(self):
        if self.fp_recipe_version_id:
            self.fp_recipe_id = self.fp_recipe_version_id.recipe_id
            if self.fp_recipe_version_id.bom_id.active and not self.bom_id:
                self.bom_id = self.fp_recipe_version_id.bom_id
            self.fp_is_trial = self.fp_recipe_version_id.state == 'trial'
        else:
            self.fp_is_trial = False

    def _check_fp_version_usable_for_new_order(self):
        for mo in self:
            if mo.fp_recipe_id and mo.product_id:
                if mo.fp_recipe_id.product_tmpl_id != mo.product_id.product_tmpl_id or (
                    mo.fp_recipe_id.product_id and mo.fp_recipe_id.product_id != mo.product_id
                ):
                    raise ValidationError(self.env._(
                        "Recipe %s does not belong to product %s.",
                        mo.fp_recipe_id.display_name, mo.product_id.display_name,
                    ))
            ver = mo.fp_recipe_version_id
            if not ver:
                continue
            if mo.fp_recipe_id and ver.recipe_id != mo.fp_recipe_id:
                raise ValidationError(self.env._(
                    "Recipe version %s does not belong to recipe %s.",
                    ver.display_name, mo.fp_recipe_id.display_name,
                ))
            if mo.product_id and (
                ver.product_tmpl_id != mo.product_id.product_tmpl_id
                or (ver.product_id and ver.product_id != mo.product_id)
            ):
                raise ValidationError(self.env._(
                    "Recipe version %s does not belong to product %s.",
                    ver.display_name, mo.product_id.display_name,
                ))
            if mo.fp_is_trial:
                if ver.state not in ('trial', 'active'):
                    raise ValidationError(self.env._(
                        "Trial orders can only use an R&D Trial or Active recipe version (got %s).", ver.state,
                    ))
            elif ver.state != 'active':
                raise ValidationError(self.env._(
                    "Normal manufacturing orders can only use an Active recipe version (version %s is %s).",
                    ver.display_name, ver.state,
                ))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('bom_id') and not vals.get('fp_recipe_version_id'):
                bom = self.env['mrp.bom'].browse(vals['bom_id'])
                if bom.fp_recipe_version_id:
                    vals['fp_recipe_id'] = bom.fp_recipe_id.id
                    vals['fp_recipe_version_id'] = bom.fp_recipe_version_id.id
            elif vals.get('fp_recipe_version_id'):
                ver = self.env['fp.recipe.version'].browse(vals['fp_recipe_version_id'])
                if not vals.get('fp_recipe_id'):
                    vals['fp_recipe_id'] = ver.recipe_id.id
                if 'fp_is_trial' not in vals and ver.state == 'trial':
                    vals['fp_is_trial'] = True
        mos = super().create(vals_list)
        mos._check_fp_version_usable_for_new_order()
        return mos

    def write(self, vals):
        res = super().write(vals)
        if 'fp_recipe_version_id' in vals or 'fp_is_trial' in vals:
            self.filtered(lambda m: m.state == 'draft')._check_fp_version_usable_for_new_order()
        return res

    def _populate_trial_moves_from_version(self):
        for mo in self:
            if not (mo.fp_is_trial and mo.fp_recipe_version_id and not mo.move_raw_ids and not mo.bom_id):
                continue
            scaled = mo.fp_recipe_version_id.scale_by_output(mo.product_qty, uom=mo.product_uom_id)
            raw_vals = []
            for line_data in scaled['lines']:
                product = self.env['product.product'].browse(line_data['product_id'])
                uom = self.env['uom.uom'].browse(line_data['uom_id'])
                raw_vals.append(Command.create(
                    mo._get_move_raw_values(product, line_data['scaled_qty'], uom)
                ))
            if raw_vals:
                mo.move_raw_ids = raw_vals

    def action_confirm(self):
        self.filtered(lambda m: m.state == 'draft')._check_fp_version_usable_for_new_order()
        self._populate_trial_moves_from_version()
        return super().action_confirm()

    def _post_inventory(self, cancel_backorder=False):
        res = super()._post_inventory(cancel_backorder=cancel_backorder)
        for mo in self.filtered(lambda m: m.fp_is_trial and m.lot_producing_ids):
            for lot in mo.lot_producing_ids:
                if lot.fp_qa_state != 'trial':
                    lot.sudo().with_context(
                        fp_reason=self.env._("R&D Trial order %s output is non-saleable.", mo.name)
                    ).write({'fp_qa_state': 'trial'})
        return res

    def action_apply_substitute(self, move, substitute):
        """Replace a raw material move's product with an approved substitute, applying its ratio."""
        self.ensure_one()
        if not substitute or not substitute.can_use_on_order():
            raise UserError(self.env._("Substitute '%s' is not QA-approved and cannot be used.", substitute.display_name))
        if substitute.version_id != self.fp_recipe_version_id:
            raise UserError(self.env._("Substitute does not belong to this order's recipe version."))
        if move.raw_material_production_id != self:
            raise UserError(self.env._("The move does not belong to this manufacturing order."))
        if move.product_id != substitute.original_product_id:
            raise UserError(self.env._("Substitute does not match the move's original ingredient."))
        if move.state in ('done', 'cancel'):
            raise UserError(self.env._("Cannot substitute a completed or cancelled move."))

        new_qty = substitute.uom_id.round(move.product_uom_qty * substitute.ratio)
        old_name = move.product_id.display_name
        move.write({
            'product_id': substitute.substitute_product_id.id,
            'product_uom': substitute.uom_id.id,
            'product_uom_qty': new_qty,
        })
        self.message_post(body=self.env._(
            "Applied approved substitute %(sub)s in place of %(orig)s (ratio %(ratio).4f, new qty %(qty).2f %(uom)s).",
            sub=substitute.substitute_product_id.display_name,
            orig=old_name,
            ratio=substitute.ratio,
            qty=new_qty,
            uom=substitute.uom_id.name,
        ))
        return True

    def action_open_substitute_wizard(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._("Apply Approved Substitute"),
            'res_model': 'fp.mo.substitute.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_production_id': self.id},
        }
