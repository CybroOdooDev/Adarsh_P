# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

import pytz

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError


class FpAddShiftWizard(models.TransientModel):
    _name = 'fp.add.shift.wizard'
    _description = 'Add Shifts Wizard'

    assign_to = fields.Selection([
        ('selected', 'Selected Employees'),
        ('all', 'All Eligible Employees'),
    ], default='selected', required=True)
    employee_ids = fields.Many2many(
        'hr.employee',
        'fp_add_shift_wiz_employee_rel',
        'wizard_id',
        'employee_id',
        string='Employees',
        domain="[('fp_floor_eligible', '=', True), ('company_id', '=', company_id)]",
    )
    date_from = fields.Date(
        string='From Date',
        required=True,
        default=fields.Date.context_today,
    )
    date_to = fields.Date(
        string='To Date',
        required=True,
        default=fields.Date.context_today,
    )
    shift_id = fields.Many2one(
        'fp.work.shift',
        domain="['|', ('company_id', '=', False), ('company_id', '=', company_id)]",
        help="Leave empty to use each employee's Usual Shift from their Food Safety tab.",
    )
    role_id = fields.Many2one(
        'fp.plant.role',
        string='Plant Role',
        domain="['|', ('company_id', '=', False), ('company_id', '=', company_id)]",
        help="Leave empty to use each employee's Primary Plant Role from their Food Safety tab.",
    )
    line_id = fields.Many2one(
        'mrp.workcenter',
        string='Production Line',
        domain="['|', ('company_id', '=', False), ('company_id', '=', company_id)]",
        help="Optional: also create or update the Crew to Line Assignment for this line.",
    )
    note = fields.Char()
    cert_warning = fields.Text(
        compute='_compute_cert_warning',
    )
    company_id = fields.Many2one(
        'res.company',
        required=True,
        default=lambda self: self.env.company,
    )

    @api.depends('assign_to', 'employee_ids', 'role_id', 'date_from', 'date_to', 'company_id')
    def _compute_cert_warning(self):
        for wiz in self:
            if wiz.assign_to == 'all':
                employees = self.env['hr.employee'].search([
                    ('company_id', '=', wiz.company_id.id),
                    ('fp_floor_eligible', '=', True),
                ])
            else:
                employees = wiz.employee_ids
            target_date = wiz.date_from or fields.Date.context_today(wiz)
            warnings = []
            for emp in employees:
                contract_issue = emp._fp_check_contract(target_date)
                if contract_issue:
                    warnings.append(contract_issue)
                role = wiz.role_id or emp.fp_plant_role_id
                if not role:
                    continue
                issues = role._fp_check_employee_certs(emp, target_date)
                if issues:
                    details = ', '.join(
                        self.env._("%(cert)s (%(status)s)", cert=name, status=status.title())
                        for name, status in issues
                    )
                    warnings.append(self.env._(
                        "Certification issue for %(employee)s (%(role)s) on %(date)s: %(details)s.",
                        employee=emp.display_name,
                        role=role.display_name,
                        date=target_date,
                        details=details,
                    ))
            wiz.cert_warning = '\n'.join(warnings) if warnings else False

    @api.onchange('employee_ids', 'assign_to')
    def _onchange_employee_ids(self):
        if self.assign_to == 'all':
            employees = self.env['hr.employee'].search([
                ('company_id', '=', self.company_id.id),
                ('fp_floor_eligible', '=', True),
            ])
        else:
            employees = self.employee_ids
        if not employees:
            self.shift_id = False
            self.role_id = False
            return
        shifts = employees.mapped('fp_shift_id')
        roles = employees.mapped('fp_plant_role_id')
        self.shift_id = shifts[0] if len(shifts) == 1 and all(e.fp_shift_id for e in employees) else False
        self.role_id = roles[0] if len(roles) == 1 and all(e.fp_plant_role_id for e in employees) else False

    @api.constrains('date_from', 'date_to')
    def _check_dates(self):
        for wiz in self:
            if wiz.date_to < wiz.date_from:
                raise ValidationError(self.env._("'To Date' must be on or after 'From Date'."))

    def action_create_shifts(self):
        self.ensure_one()
        if self.assign_to == 'all':
            employees = self.env['hr.employee'].search([
                ('company_id', '=', self.company_id.id),
                ('fp_floor_eligible', '=', True),
            ])
        else:
            employees = self.employee_ids

        if not employees:
            raise UserError(self.env._("Please select at least one eligible employee."))

        Roster = self.env['fp.shift.roster']
        Assignment = self.env['fp.line.assignment']
        AssignmentLine = self.env['fp.line.assignment.line']
        tz = pytz.timezone(self.env.user.tz or 'UTC')
        created = 0
        skipped_overlap = 0
        skipped_no_shift = 0
        crew_added = 0
        crew_skipped_busy = 0

        day_count = (self.date_to - self.date_from).days + 1
        for offset in range(day_count):
            day = self.date_from + timedelta(days=offset)
            for emp in employees:
                if self.assign_to == 'all' and emp._fp_check_contract(day):
                    continue
                shift = self.shift_id or emp.fp_shift_id
                if not shift:
                    skipped_no_shift += 1
                    continue
                role = self.role_id or emp.fp_plant_role_id
                start_dt, end_dt = shift._fp_shift_window(day, tz=tz)
                overlap = Roster.search_count([
                    ('employee_id', '=', emp.id),
                    ('state', 'in', ('draft', 'published')),
                    ('date', '>=', day - timedelta(days=1)),
                    ('date', '<=', day + timedelta(days=1)),
                    ('start_datetime', '<', end_dt),
                    ('end_datetime', '>', start_dt),
                ])
                if overlap:
                    skipped_overlap += 1
                else:
                    Roster.create({
                        'employee_id': emp.id,
                        'date': day,
                        'shift_id': shift.id,
                        'role_id': role.id if role else False,
                        'state': 'draft',
                        'company_id': self.company_id.id,
                        'note': self.note,
                    })
                    created += 1

                if self.line_id:
                    # Skip if marked Leave for this date & shift
                    on_leave = Roster.search_count([
                        ('employee_id', '=', emp.id),
                        ('date', '=', day),
                        ('shift_id', '=', shift.id),
                        ('company_id', '=', self.company_id.id),
                        ('state', '=', 'leave'),
                    ])
                    if on_leave:
                        continue
                    already_assigned = AssignmentLine.search_count([
                        ('employee_id', '=', emp.id),
                        ('date', '=', day),
                        ('shift_id', '=', shift.id),
                        ('company_id', '=', self.company_id.id),
                    ])
                    if already_assigned:
                        crew_skipped_busy += 1
                        continue
                    assignment = Assignment.search([
                        ('line_id', '=', self.line_id.id),
                        ('date', '=', day),
                        ('shift_id', '=', shift.id),
                        ('company_id', '=', self.company_id.id),
                    ], limit=1)
                    if not assignment:
                        assignment = Assignment.create({
                            'line_id': self.line_id.id,
                            'date': day,
                            'shift_id': shift.id,
                            'company_id': self.company_id.id,
                        })
                    AssignmentLine.create({
                        'assignment_id': assignment.id,
                        'employee_id': emp.id,
                        'role_id': role.id if role else False,
                    })
                    crew_added += 1

        parts = [self.env._("%s shift(s) created.", created)]
        if skipped_overlap:
            parts.append(self.env._("%s skipped (overlap).", skipped_overlap))
        if skipped_no_shift:
            parts.append(self.env._("%s skipped (no shift set).", skipped_no_shift))
        if self.line_id:
            parts.append(self.env._("%(count)s assigned to %(line)s.", count=crew_added, line=self.line_id.display_name))
            if crew_skipped_busy:
                parts.append(self.env._("%s already on a line.", crew_skipped_busy))

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': self.env._("Shift Planning"),
                'message': ' '.join(parts),
                'type': 'success' if created else 'warning',
                'sticky': False,
                'next': {'type': 'ir.actions.act_window_close'},
            },
        }

