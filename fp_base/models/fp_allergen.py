# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import fields, models


class FpAllergen(models.Model):
    _name = 'fp.allergen'
    _inherit = ['fp.master']
    _description = 'Allergen'

    set_ids = fields.Many2many(
        'fp.allergen.set', 'fp_allergen_set_rel', 'allergen_id', 'set_id', string='Regional sets',
    )

    _code_uniq = models.Constraint('unique(code)', "The allergen code must be unique.")
