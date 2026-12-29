# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import fields, models


class FpPlantRole(models.Model):
    """A shop-floor role in a food plant, for example Line Supervisor or Mixer Operator."""

    _name = 'fp.plant.role'
    _inherit = ['fp.audit.mixin']
    _description = 'Plant Role'
    _order = 'sequence, name, id'
    _check_company_auto = True
    _fp_audit_fields = ('name', 'code', 'active', 'note')

    name = fields.Char(string='Role Name', required=True, translate=True)
    code = fields.Char(index=True)
    sequence = fields.Integer(default=10)
    color = fields.Integer(string='Color Index')
    active = fields.Boolean(default=True)
    company_id = fields.Many2one(
        'res.company',
        index=True,
        default=lambda self: self.env.company,
        help="Leave empty to share this role across all companies.",
    )
    hourly_rate = fields.Float(
        digits=(16, 2),
        default=0.0,
        help="Default hourly wage rate for this plant role (used for Batch Labour Cost if the employee has no override).",
    )
    required_certification_ids = fields.Many2many(
        'hr.skill',
        'fp_plant_role_required_cert_rel',
        'role_id',
        'skill_id',
        string='Required Certifications',
        domain="[('skill_type_id.is_certification', '=', True)]",
        help="Certifications an employee must hold on their Certifications tab for this role.",
    )
    note = fields.Text(string='Description')
    employee_count = fields.Integer(
        string='Employees',
        compute='_compute_employee_count',
    )

    _name_company_uniq = models.Constraint(
        'unique(company_id, name)',
        "A plant role with this name already exists for this company.",
    )

    def _compute_employee_count(self):
        counts = dict(self.env['hr.employee'].sudo()._read_group(
            [('fp_plant_role_id', 'in', self.ids)],
            ['fp_plant_role_id'],
            ['__count'],
        ))
        for role in self:
            role.employee_count = counts.get(role, 0)

    def _fp_check_employee_certs(self, employee, target_date):
        """Return list of (cert_name, status) tuples for missing/expired required certs.

        status is one of: 'missing', 'expired'.
        """
        self.ensure_one()
        if not self.required_certification_ids or not employee:
            return []
        target_date = target_date or fields.Date.context_today(self)
        emp_id = employee._origin.id or employee.id
        cert_ids = self.required_certification_ids._origin.ids or self.required_certification_ids.ids
        emp_certs = self.env['hr.employee.skill'].sudo().search([
            ('employee_id', '=', emp_id),
            ('skill_id', 'in', cert_ids),
        ])
        issues = []
        for cert in self.required_certification_ids:
            cert_id = cert._origin.id or cert.id
            matching = emp_certs.filtered(lambda c: c.skill_id.id == cert_id)
            if not matching:
                issues.append((cert.name, 'missing'))
                continue
            valid = matching.filtered(
                lambda c: (not c.valid_from or c.valid_from <= target_date)
                and (not c.valid_to or c.valid_to >= target_date)
            )
            if not valid:
                issues.append((cert.name, 'expired'))
        return issues

    def action_view_employees(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._('Employees - %s', self.name),
            'res_model': 'hr.employee',
            'view_mode': 'list,kanban,form',
            'domain': [('fp_plant_role_id', '=', self.id)],
            'context': {'default_fp_plant_role_id': self.id},
        }
