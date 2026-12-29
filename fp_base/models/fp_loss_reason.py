# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import fields, models


class FpLossReason(models.Model):
    _name = 'fp.loss.reason'
    _inherit = ['fp.master']
    _description = 'Process Loss Reason'

    category = fields.Selection(
        [('process', 'Process'), ('quality', 'Quality'), ('handling', 'Handling'), ('other', 'Other')],
        default='process', required=True,
    )

    _code_uniq = models.Constraint('unique(code)', "The loss reason code must be unique.")
