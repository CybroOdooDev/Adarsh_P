# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import fields, models


class FpQcParameter(models.Model):
    _name = 'fp.qc.parameter'
    _inherit = ['fp.master']
    _description = 'Quality Control Parameter'

    quantity_kind = fields.Selection(
        [('other', 'Other'), ('temperature', 'Temperature'), ('weight', 'Weight')],
        string='Kind', default='other', required=True,
        help="Limits of a temperature or weight parameter are stored in Celsius or kilogram"
             " and shown in the company unit.",
    )
    uom_name = fields.Char(string='Unit label', help="Free label such as %, pH or Brix.")

    _code_uniq = models.Constraint('unique(code)', "The parameter code must be unique.")
