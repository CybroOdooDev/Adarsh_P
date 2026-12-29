# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import fields, models


class FpDietaryMark(models.Model):
    _name = 'fp.dietary.mark'
    _inherit = ['fp.master']
    _description = 'Dietary or Certification Mark'

    mark_type = fields.Selection(
        [('dietary', 'Dietary'), ('certification', 'Certification')], default='dietary', required=True,
    )

    _code_uniq = models.Constraint('unique(code)', "The mark code must be unique.")
