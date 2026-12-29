# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import fields, models


class FpMaster(models.AbstractModel):
    """Common shape of the food master lists."""

    _name = 'fp.master'
    _inherit = ['fp.audit.mixin']
    _description = 'Food Processing Master'
    _order = 'sequence, name, id'
    _fp_audit_fields = ('name', 'code', 'active')

    name = fields.Char(required=True, translate=True)
    code = fields.Char(index=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    description = fields.Text(translate=True)
