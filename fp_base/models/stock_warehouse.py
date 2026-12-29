# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import fields, models


class StockWarehouse(models.Model):
    """A warehouse is a plant for the suite."""

    _inherit = 'stock.warehouse'

    fp_regulatory_profile_id = fields.Many2one(
        'fp.regulatory.profile', string='Regulatory profile',
        help="Overrides the company profile for this plant.",
    )
