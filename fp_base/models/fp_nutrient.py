# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import fields, models


class FpNutrient(models.Model):
    _name = 'fp.nutrient'
    _inherit = ['fp.master']
    _description = 'Nutrient'

    unit = fields.Selection(
        [('g', 'g'), ('mg', 'mg'), ('ug', 'ug'), ('kcal', 'kcal'), ('kj', 'kJ')],
        string='Unit per 100 g', default='g', required=True,
    )

    _code_uniq = models.Constraint('unique(code)', "The nutrient code must be unique.")
