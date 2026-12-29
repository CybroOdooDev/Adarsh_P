# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import fields, models


class FpCcp(models.Model):
    """Library entry of a critical control point: what is measured, the usual
    critical limit and how it is monitored. A HACCP plan copies it and may
    change the limit for its own process."""

    _name = 'fp.ccp'
    _inherit = ['fp.master', 'fp.ccp.limit.mixin']
    _description = 'Critical Control Point'
    _fp_audit_fields = ('name', 'code', 'active', 'parameter_id', 'limit_type', 'min_limit', 'max_limit')

    parameter_id = fields.Many2one(required=True)
    limit_type = fields.Selection(default='max')
    hazard_ids = fields.Many2many(
        'fp.hazard', 'fp_ccp_hazard_rel', 'ccp_id', 'hazard_id', string='Hazards controlled',
    )
    monitoring_method = fields.Text(help="How and how often the CCP is measured.")
    corrective_action = fields.Text(help="What the operator does when the critical limit is exceeded.")

    _code_uniq = models.Constraint('unique(code)', "The CCP code must be unique.")
