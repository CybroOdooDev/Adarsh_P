# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import fields, models


class ResCompany(models.Model):
    _inherit = 'res.company'

    fp_regulatory_profile_id = fields.Many2one('fp.regulatory.profile', string='Regulatory profile')
    fp_unit_system = fields.Selection(
        [('metric', 'Metric'), ('imperial', 'Imperial')], string='Unit system', default='metric', required=True,
    )
    fp_temperature_unit = fields.Selection(
        [('c', 'Celsius'), ('f', 'Fahrenheit')], string='Temperature unit', default='c', required=True,
    )

    def _fp_get_profile(self, plant=None):
        """Regulatory profile of a plant, else of the company."""
        self.ensure_one()
        return (plant and plant.fp_regulatory_profile_id) or self.fp_regulatory_profile_id

    def _fp_get_blocked_location(self):
        """Blocked location of the company, created under its first warehouse when missing."""
        self.ensure_one()
        Location = self.env['stock.location'].sudo()
        blocked = Location.search([('fp_is_blocked', '=', True), ('company_id', '=', self.id)], limit=1)
        if blocked:
            return blocked
        warehouse = self.env['stock.warehouse'].sudo().search([('company_id', '=', self.id)], limit=1)
        return Location.create({
            'name': 'Blocked',
            'usage': 'internal',
            'location_id': warehouse.view_location_id.id if warehouse else False,
            'company_id': self.id,
            'fp_is_blocked': True,
        })
