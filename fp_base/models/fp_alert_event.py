# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import fields, models


class FpAlertEvent(models.Model):
    _name = 'fp.alert.event'
    _inherit = ['fp.master']
    _description = 'Alert Event'

    critical = fields.Boolean(help="Critical alerts cannot be switched off by a user.")
    rule_ids = fields.One2many('fp.alert.rule', 'event_id', string='Recipients')

    _code_uniq = models.Constraint('unique(code)', "The alert event code must be unique.")
