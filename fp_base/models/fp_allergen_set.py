# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import fields, models


class FpAllergenSet(models.Model):
    _name = 'fp.allergen.set'
    _inherit = ['fp.master']
    _description = 'Regional Allergen Set'

    allergen_ids = fields.Many2many(
        'fp.allergen', 'fp_allergen_set_rel', 'set_id', 'allergen_id', string='Allergens',
    )

    _code_uniq = models.Constraint('unique(code)', "The allergen set code must be unique.")
