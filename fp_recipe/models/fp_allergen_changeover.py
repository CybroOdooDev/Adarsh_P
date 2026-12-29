# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models


class FpAllergenChangeover(models.Model):
    """Allergen changeover and cleaning verification rule between products or allergens.

    Used by fp_production (pre-start check) and fp_planning (allergen-aware sequencing).
    """

    _name = 'fp.allergen.changeover'
    _inherit = ['mail.thread', 'fp.audit.mixin']
    _description = 'Allergen Changeover Rule'
    _order = 'id desc'
    _check_company_auto = True
    _fp_audit_fields = (
        'from_product_id', 'to_product_id', 'from_allergen_id', 'to_allergen_id',
        'changeover_type', 'cleaning_level', 'cleaning_verification_required',
        'estimated_cleaning_minutes', 'active',
    )

    name = fields.Char(compute='_compute_name', store=True)
    company_id = fields.Many2one(
        'res.company', required=True, index=True, default=lambda self: self.env.company,
    )
    from_product_id = fields.Many2one(
        'product.template', string='Previous Product', check_company=True, index=True,
        domain="[('fp_is_food', '=', True)]",
    )
    to_product_id = fields.Many2one(
        'product.template', string='Next Product', check_company=True, index=True,
        domain="[('fp_is_food', '=', True)]",
    )
    from_allergen_id = fields.Many2one('fp.allergen', string='Previous Allergen')
    to_allergen_id = fields.Many2one('fp.allergen', string='Next Allergen')
    changeover_type = fields.Selection([
        ('allergen_free_after_allergen', 'Allergen-free after Allergen'),
        ('allergen_after_allergen', 'Different Allergen after Allergen'),
        ('same_allergen', 'Same Allergen Profile'),
        ('custom', 'Custom Product Pair'),
    ], default='allergen_free_after_allergen', required=True, tracking=True)
    cleaning_level = fields.Selection([
        ('none', 'No Special Cleaning'),
        ('standard', 'Standard Rinse / Wipe'),
        ('full_wash', 'Full Allergen Washdown'),
        ('swab_verify', 'Full Wash + Swab Verification'),
    ], default='swab_verify', required=True, tracking=True)
    cleaning_verification_required = fields.Boolean(
        string='Cleaning Verification Required', default=True, tracking=True,
    )
    estimated_cleaning_minutes = fields.Float(string='Estimated Cleaning (min)', default=30.0)
    cleaning_instructions = fields.Text(string='Cleaning Instructions')
    active = fields.Boolean(default=True)

    @api.depends('from_product_id', 'to_product_id', 'from_allergen_id', 'to_allergen_id', 'changeover_type')
    def _compute_name(self):
        for rec in self:
            if rec.from_product_id or rec.to_product_id:
                src = rec.from_product_id.name or self.env._("Any")
                dst = rec.to_product_id.name or self.env._("Any")
                rec.name = f"{src} -> {dst}"
            elif rec.from_allergen_id or rec.to_allergen_id:
                src = rec.from_allergen_id.name or self.env._("None")
                dst = rec.to_allergen_id.name or self.env._("None")
                rec.name = f"{src} -> {dst}"
            else:
                rec.name = dict(rec._fields['changeover_type']._description_selection(self.env)).get(
                    rec.changeover_type, rec.changeover_type
                )

    @api.model
    def _as_product_template(self, obj):
        if not obj:
            return self.env['product.template']
        if obj._name == 'product.template':
            return obj
        if obj._name == 'product.product':
            return obj.product_tmpl_id
        if obj._name == 'fp.recipe.version':
            return obj.product_tmpl_id
        return self.env['product.template']

    @api.model
    def _allergens_for(self, obj):
        if not obj:
            return self.env['fp.allergen']
        if obj._name == 'fp.recipe.version':
            return obj.allergen_ids | obj.may_contain_allergen_ids
        tmpl = self._as_product_template(obj)
        return tmpl.fp_allergen_ids | tmpl.fp_may_contain_allergen_ids

    @api.model
    def check_changeover(self, from_product, to_product, company=None):
        """Evaluate allergen changeover and cleaning verification requirement between two products or versions."""
        company = company or self.env.company
        from_tmpl = self._as_product_template(from_product)
        to_tmpl = self._as_product_template(to_product)

        # 1. Check explicit product-pair rule
        if from_tmpl and to_tmpl:
            rule = self.search([
                ('company_id', '=', company.id),
                ('active', '=', True),
                ('from_product_id', '=', from_tmpl.id),
                ('to_product_id', '=', to_tmpl.id),
            ], limit=1)
            if rule:
                return {
                    'cleaning_verification_required': rule.cleaning_verification_required,
                    'cleaning_level': rule.cleaning_level,
                    'changeover_type': rule.changeover_type,
                    'estimated_cleaning_minutes': rule.estimated_cleaning_minutes,
                    'risk_allergen_ids': (self._allergens_for(from_product) - self._allergens_for(to_product)).ids,
                    'rule_id': rule.id,
                    'instructions': rule.cleaning_instructions or '',
                }

        # 2. Evaluate allergen profiles dynamically (and check allergen-level rule if any)
        from_allergens = self._allergens_for(from_product)
        to_allergens = self._allergens_for(to_product)
        risk_allergens = from_allergens - to_allergens
        if not risk_allergens:
            return {
                'cleaning_verification_required': False,
                'cleaning_level': 'none',
                'changeover_type': 'same_allergen',
                'estimated_cleaning_minutes': 0.0,
                'risk_allergen_ids': [],
                'rule_id': False,
                'instructions': '',
            }

        changeover_type = 'allergen_free_after_allergen' if not to_allergens else 'allergen_after_allergen'
        allergen_rule = self.search([
            ('company_id', '=', company.id),
            ('active', '=', True),
            ('from_product_id', '=', False),
            ('to_product_id', '=', False),
            ('from_allergen_id', 'in', risk_allergens.ids),
            '|', ('to_allergen_id', '=', False), ('to_allergen_id', 'in', to_allergens.ids),
        ], limit=1)
        if allergen_rule:
            return {
                'cleaning_verification_required': allergen_rule.cleaning_verification_required,
                'cleaning_level': allergen_rule.cleaning_level,
                'changeover_type': changeover_type,
                'estimated_cleaning_minutes': allergen_rule.estimated_cleaning_minutes,
                'risk_allergen_ids': risk_allergens.ids,
                'rule_id': allergen_rule.id,
                'instructions': allergen_rule.cleaning_instructions or '',
            }

        default_level = 'swab_verify' if changeover_type == 'allergen_free_after_allergen' else 'full_wash'
        return {
            'cleaning_verification_required': True,
            'cleaning_level': default_level,
            'changeover_type': changeover_type,
            'estimated_cleaning_minutes': 45.0 if default_level == 'swab_verify' else 30.0,
            'risk_allergen_ids': risk_allergens.ids,
            'rule_id': False,
            'instructions': self.env._(
                "Clean and verify removal of allergen(s): %s",
                ', '.join(risk_allergens.mapped('name')),
            ),
        }
