# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import fields, models


class FpAlertRule(models.Model):
    _name = 'fp.alert.rule'
    _description = 'Alert Recipient Rule'

    event_id = fields.Many2one('fp.alert.event', required=True, ondelete='cascade', index=True)
    group_id = fields.Many2one('res.groups', string='Role', required=True, ondelete='cascade')
    channel = fields.Selection(
        [('activity', 'Activity'), ('message', 'Message'), ('both', 'Both')], default='both', required=True,
    )
    active = fields.Boolean(default=True)
