# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import fields, models


class FpHazard(models.Model):
    """A food safety hazard of the hazard library (biological, chemical, physical, allergen)."""

    _name = 'fp.hazard'
    _inherit = ['fp.master']
    _description = 'Food Safety Hazard'
    _fp_audit_fields = ('name', 'code', 'active', 'hazard_type')

    hazard_type = fields.Selection(
        [('biological', 'Biological'), ('chemical', 'Chemical'), ('physical', 'Physical'),
         ('allergen', 'Allergen'), ('radiological', 'Radiological')],
        string='Type', required=True, default='biological',
    )
    source = fields.Char(help="Where the hazard usually comes from, for example raw milk or worn blades.")
    control_measure = fields.Text(help="Usual way to prevent, remove or reduce the hazard.")

    _code_uniq = models.Constraint('unique(code)', "The hazard code must be unique.")
