# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import fields, models

AUDIT_TYPES = [('internal', 'Internal'), ('customer', 'Customer'), ('regulatory', 'Regulatory')]
FINDING_SEVERITIES = [
    ('observation', 'Observation'), ('minor', 'Minor'), ('major', 'Major'), ('critical', 'Critical')]


class FpAuditTemplate(models.Model):
    """A checklist: the questions copied into an audit when it starts."""

    _name = 'fp.audit.template'
    _description = 'Audit Checklist'
    _order = 'name'

    name = fields.Char(string='Checklist', required=True)
    audit_type = fields.Selection(AUDIT_TYPES, help="Leave empty to use the checklist for every type of audit.")
    line_ids = fields.One2many('fp.audit.template.line', 'template_id', string='Questions', copy=True)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one(
        'res.company', index=True, default=lambda self: self.env.company, help="Leave empty to share it between companies.")


class FpAuditTemplateLine(models.Model):
    _name = 'fp.audit.template.line'
    _description = 'Audit Checklist Question'
    _order = 'sequence, id'

    template_id = fields.Many2one('fp.audit.template', required=True, index=True, ondelete='cascade')
    sequence = fields.Integer(default=10)
    clause = fields.Char(help="Clause of the standard this question checks.")
    name = fields.Char(string='Question', required=True)
    severity = fields.Selection(
        FINDING_SEVERITIES, string='Severity if failed', default='minor', required=True,
        help="Severity proposed for the finding when the answer is non-conforming.")

    def _to_audit_line_values(self):
        self.ensure_one()
        return {'sequence': self.sequence, 'clause': self.clause, 'name': self.name, 'severity': self.severity}
