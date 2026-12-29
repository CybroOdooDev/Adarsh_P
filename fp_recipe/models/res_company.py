# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import fields, models


class ResCompany(models.Model):
    _inherit = 'res.company'

    fp_recipe_percentage_tolerance = fields.Float(
        string='Recipe Percentage Tolerance (%)', default=0.5,
        help="Allowed deviation from 100% total for percentage-based recipes.",
    )
