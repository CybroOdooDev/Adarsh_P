# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import fields, models


class FpRegulatoryProfile(models.Model):
    _name = 'fp.regulatory.profile'
    _inherit = ['fp.master']
    _description = 'Regulatory Profile'
    _fp_audit_fields = ('name', 'code', 'active', 'allergen_set_id', 'retention_months', 'label_rule_ids')

    allergen_set_id = fields.Many2one('fp.allergen.set', string='Allergen set', required=True)
    label_rule_ids = fields.Many2many(
        'fp.dietary.mark', 'fp_regulatory_profile_mark_rel', 'profile_id', 'mark_id',
        string='Label marks allowed',
    )
    label_rules = fields.Text(help="Label content rules for this regulation (free text).")
    retention_months = fields.Integer(
        string='Record retention (months)', default=24,
        help="How long batch and food safety records are kept.",
    )
    mandatory_records = fields.Text(help="Records the regulation requires, one per line.")

    _code_uniq = models.Constraint('unique(code)', "The profile code must be unique.")
