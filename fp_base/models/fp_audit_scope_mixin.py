# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import ValidationError

from .fp_audit_template import AUDIT_TYPES


class FpAuditScopeMixin(models.AbstractModel):
    """What is audited, by whom and against what: shared by an audit and the programme that plans it."""

    _name = 'fp.audit.scope.mixin'
    _description = 'Audit Scope'

    audit_type = fields.Selection(AUDIT_TYPES, string='Type', required=True, default='internal', index=True)
    partner_id = fields.Many2one('res.partner', string='Customer', index='btree_not_null')
    authority = fields.Char(help="Regulator or inspection body, for example FSSAI or FDA.")
    plant_id = fields.Many2one('stock.warehouse', string='Plant', index='btree_not_null', check_company=True)
    area_id = fields.Many2one(
        'fp.production.area', string='Area', index='btree_not_null', check_company=True,
        domain="[('plant_id', '=?', plant_id)]")
    template_id = fields.Many2one(
        'fp.audit.template', string='Checklist', check_company=True,
        domain="['|', ('audit_type', '=', False), ('audit_type', '=', audit_type)]")
    lead_auditor_id = fields.Many2one(
        'res.users', string='Responsible', default=lambda self: self.env.user,
        help="Lead auditor of an internal audit; your contact person for a customer or regulatory audit.")
    scope = fields.Text()
    company_id = fields.Many2one('res.company', required=True, index=True, default=lambda self: self.env.company)

    def _fp_scope_fields(self):
        return ('audit_type', 'partner_id', 'authority', 'plant_id', 'area_id', 'template_id',
                'lead_auditor_id', 'scope', 'company_id')

    @api.onchange('area_id')
    def _onchange_area_id(self):
        if self.area_id:
            self.plant_id = self.area_id.plant_id

    @api.onchange('plant_id')
    def _onchange_plant_id(self):
        if self.plant_id and self.area_id.plant_id != self.plant_id:
            self.area_id = False

    @api.onchange('audit_type')
    def _onchange_audit_type(self):
        if self.template_id.audit_type and self.template_id.audit_type != self.audit_type:
            self.template_id = False
        if self.audit_type != 'customer':
            self.partner_id = False
        if self.audit_type != 'regulatory':
            self.authority = False

    @api.constrains('audit_type', 'partner_id', 'authority', 'plant_id', 'area_id')
    def _check_scope(self):
        for record in self:
            if record.audit_type == 'customer' and not record.partner_id:
                raise ValidationError(self.env._("Select the customer of a customer audit."))
            if record.audit_type == 'regulatory' and not record.authority:
                raise ValidationError(self.env._("Enter the authority of a regulatory audit."))
            if record.area_id and record.area_id.plant_id != record.plant_id:
                raise ValidationError(self.env._("Area %s is not in the selected plant.", record.area_id.display_name))
