# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models


class FpStorageClass(models.Model):
    _name = 'fp.storage.class'
    _inherit = ['fp.master']
    _description = 'Storage Class'

    min_temperature = fields.Float(string='Min temperature (C)', help="Stored in Celsius.")
    max_temperature = fields.Float(string='Max temperature (C)', help="Stored in Celsius.")
    segregated = fields.Boolean(help="Must be kept apart from other classes (allergen, quarantine).")

    location_ids = fields.Many2many(
        'stock.location', 'fp_storage_class_location_rel', 'storage_class_id', 'location_id',
        string='Locations', domain=[('usage', '=', 'internal')],
        help="Internal locations where products of this class are stored.",
    )

    segregation_rule_ids = fields.Many2many(
        'fp.storage.segregation.rule', string='Segregation rules', compute='_compute_segregation_rule_ids',
        help="Rules that keep this class apart from other classes, from either side of the rule.",
    )

    _code_uniq = models.Constraint('unique(code)', "The storage class code must be unique.")

    @api.depends_context('company')
    def _compute_segregation_rule_ids(self):
        Rule = self.env['fp.storage.segregation.rule']
        for storage in self:
            storage.segregation_rule_ids = Rule._fp_rules_for(storage._origin, self.env.company) if storage._origin.id else Rule
