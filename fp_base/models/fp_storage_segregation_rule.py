# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import ValidationError

SEGREGATION_SCOPES = [
    ('location', 'Same location'),
    ('parent', 'Same room (parent location)'),
    ('warehouse', 'Same warehouse'),
]


class FpStorageSegregationRule(models.Model):
    """One cell of the segregation matrix: two storage classes that must not be stored together.

    A rule is symmetric: "A with B" also forbids "B with A". The scope says how far apart the
    two must be kept, and the action whether a breach blocks the move or only leaves a note.
    """

    _name = 'fp.storage.segregation.rule'
    _inherit = ['fp.audit.mixin']
    _description = 'Storage Segregation Rule'
    _order = 'class_a_id, class_b_id, id'
    _fp_audit_fields = ('class_a_id', 'class_b_id', 'scope', 'action', 'active')

    class_a_id = fields.Many2one('fp.storage.class', string='Storage class', required=True,
                                 ondelete='cascade', index=True)
    class_b_id = fields.Many2one('fp.storage.class', string='Must be kept apart from', required=True,
                                 ondelete='cascade', index=True)
    scope = fields.Selection(
        SEGREGATION_SCOPES, required=True, default='location',
        help="Same location: not in the same bin or shelf (or any location under it).\n"
             "Same room: not anywhere under the same parent location.\n"
             "Same warehouse: not anywhere in the same warehouse.",
    )
    action = fields.Selection(
        [('block', 'Block'), ('warn', 'Warn')], required=True, default='block',
        help="Block stops the move; a Food Processing Manager can override it with a reason.\n"
             "Warn lets the move through and posts a note on the transfer.",
    )
    note = fields.Char(string='Reason', help="Why the classes are kept apart, for example nut cross-contact.")
    company_id = fields.Many2one('res.company', string='Company', index=True,
                                 help="Leave empty to apply the rule in every company.")
    active = fields.Boolean(default=True)

    _classes_differ = models.Constraint(
        'CHECK(class_a_id != class_b_id)', "A storage class cannot be kept apart from itself.")

    @api.depends('class_a_id', 'class_b_id')
    def _compute_display_name(self):
        for rule in self:
            rule.display_name = f"{rule.class_a_id.name or ''} / {rule.class_b_id.name or ''}"

    @api.constrains('class_a_id', 'class_b_id', 'scope', 'company_id', 'active')
    def _check_unique_pair(self):
        for rule in self.filtered('active'):
            duplicate = self.search([
                ('id', '!=', rule.id), ('scope', '=', rule.scope), ('company_id', '=', rule.company_id.id),
                '|', '&', ('class_a_id', '=', rule.class_a_id.id), ('class_b_id', '=', rule.class_b_id.id),
                '&', ('class_a_id', '=', rule.class_b_id.id), ('class_b_id', '=', rule.class_a_id.id),
            ], limit=1)
            if duplicate:
                raise ValidationError(self.env._(
                    "A rule keeping %(a)s and %(b)s apart with this scope already exists.",
                    a=rule.class_a_id.name, b=rule.class_b_id.name))

    @api.model
    def _fp_rules_for(self, storage_class, company):
        """Active rules that name ``storage_class`` on either side and apply in ``company``."""
        return self.search([
            '|', ('class_a_id', '=', storage_class.id), ('class_b_id', '=', storage_class.id),
            '|', ('company_id', '=', False), ('company_id', '=', company.id),
        ])

    def _fp_other_class(self, storage_class):
        self.ensure_one()
        return self.class_b_id if self.class_a_id == storage_class else self.class_a_id


class FpGateCheck(models.AbstractModel):
    _inherit = 'fp.gate.check'

    @api.model
    def _fp_gate_rules(self, event, record):
        """Add the segregation matrix to the putaway gate (move lines being done)."""
        failures = super()._fp_gate_rules(event, record)
        if event == 'putaway' and record and record._name == 'stock.move.line':
            failures += [('storage_segregation', message)
                         for message in record._fp_segregation_conflicts('block')]
        return failures
