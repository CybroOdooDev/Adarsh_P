# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError


class FpLineAssignment(models.Model):
    """Daily/shift crew assigned to run a specific production line."""

    _name = 'fp.line.assignment'
    _inherit = ['mail.thread', 'fp.audit.mixin']
    _description = 'Crew to Line Assignment'
    _order = 'date desc, shift_id, line_id, id'
    _check_company_auto = True
    _fp_audit_fields = ('date', 'shift_id', 'line_id', 'state', 'assigned_count', 'note')

    name = fields.Char(compute='_compute_name', store=True)
    date = fields.Date(
        required=True,
        default=fields.Date.context_today,
        index=True,
        tracking=True,
    )
    shift_id = fields.Many2one(
        'fp.work.shift',
        required=True,
        index=True,
        tracking=True,
        domain="['|', ('company_id', '=', False), ('company_id', '=', company_id)]",
    )
    line_id = fields.Many2one(
        'mrp.workcenter',
        string='Production Line',
        required=True,
        index=True,
        tracking=True,
        check_company=True,
    )
    plant_id = fields.Many2one(related='line_id.plant_id', string='Plant', store=True)
    area_id = fields.Many2one(related='line_id.area_id', string='Production Area', store=True)
    company_id = fields.Many2one(
        'res.company',
        required=True,
        index=True,
        default=lambda self: self.env.company,
    )
    assigned_count = fields.Integer(
        string='Headcount',
        compute='_compute_headcount',
        store=True,
    )
    crew_ids = fields.One2many(
        'fp.line.assignment.line',
        'assignment_id',
        string='Assigned Crew',
        copy=True,
    )
    warning_message = fields.Text(
        string='Warnings',
        compute='_compute_warning_message',
    )
    state = fields.Selection([
        ('draft', 'Draft'),
        ('confirmed', 'Confirmed'),
        ('done', 'Done'),
    ], string='Status', default='draft', required=True, index=True, tracking=True)
    note = fields.Text(string='Notes')

    _line_date_shift_uniq = models.Constraint(
        'unique(line_id, date, shift_id, company_id)',
        "A crew assignment already exists for this production line, date, and shift.",
    )

    @api.depends('line_id.name', 'date', 'shift_id.name')
    def _compute_name(self):
        for rec in self:
            line = rec.line_id.name or ''
            day = rec.date or ''
            shift = rec.shift_id.name or ''
            rec.name = f"{line} - {day} ({shift})" if (line or day or shift) else self.env._("New Assignment")

    @api.depends('crew_ids')
    def _compute_headcount(self):
        for rec in self:
            rec.assigned_count = len(rec.crew_ids)

    @api.depends('crew_ids.roster_state', 'crew_ids.cert_status', 'crew_ids.hygiene_status',
                 'crew_ids.role_id', 'date')
    def _compute_warning_message(self):
        for rec in self:
            warnings = []
            not_scheduled = rec.crew_ids.filtered(lambda line: line.roster_state == 'not_scheduled')
            if not_scheduled:
                names = ', '.join(not_scheduled.mapped('employee_id.name'))
                warnings.append(self.env._(
                    "Not scheduled in Shift Planning for this date/shift: %s.", names
                ))
            for member in rec.crew_ids:
                if member.role_id and member.employee_id:
                    issues = member.role_id._fp_check_employee_certs(member.employee_id, rec.date)
                    if issues:
                        details = ', '.join(
                            self.env._("%(cert)s (%(status)s)", cert=name, status=status.title())
                            for name, status in issues
                        )
                        warnings.append(self.env._(
                            "Certification issue: %(employee)s — %(details)s.",
                            employee=member.employee_id.display_name,
                            details=details,
                        ))
                if member.hygiene_status in ('not_cleared', 'missed', 'draft'):
                    label = dict(member._fields['hygiene_status'].selection).get(
                        member.hygiene_status, member.hygiene_status
                    )
                    warnings.append(self.env._(
                        "Hygiene check issue: %(employee)s — %(status)s.",
                        employee=member.employee_id.display_name,
                        status=label,
                    ))
                if member.employee_id and rec.date:
                    pending_leave = self.env['hr.leave'].sudo().search([
                        ('employee_id', '=', member.employee_id.id),
                        ('state', 'in', ('confirm', 'validate1')),
                        ('request_date_from', '<=', rec.date),
                        ('request_date_to', '>=', rec.date),
                    ], limit=1)
                    if pending_leave:
                        leave_type = pending_leave.holiday_status_id.name or self.env._('Time Off')
                        warnings.append(self.env._(
                            "Pending Time Off (waiting for approval): %(employee)s — %(leave_type)s.",
                            employee=member.employee_id.display_name,
                            leave_type=leave_type,
                        ))
            rec.warning_message = '\n'.join(warnings) if warnings else False

    def action_load_from_roster(self):
        """Add workers scheduled in Shift Planning for this date, shift, and default line."""
        self.ensure_one()
        if self.state != 'draft':
            raise UserError(self.env._("You can only load workers while the assignment is in Draft."))
        rosters = self.env['fp.shift.roster'].search([
            ('company_id', '=', self.company_id.id),
            ('date', '=', self.date),
            ('shift_id', '=', self.shift_id.id),
            ('state', 'in', ('draft', 'published')),
            ('employee_id.fp_production_line_id', '=', self.line_id.id),
            ('employee_id.fp_floor_eligible', '=', True),
        ])
        existing_emp_ids = set(self.crew_ids.mapped('employee_id').ids)
        busy_other_ids = set(self.env['fp.line.assignment.line'].search([
            ('assignment_id', '!=', self.id),
            ('date', '=', self.date),
            ('shift_id', '=', self.shift_id.id),
            ('employee_id', 'in', rosters.mapped('employee_id').ids),
        ]).mapped('employee_id').ids)
        vals = []
        for r in rosters:
            if r.employee_id.id in existing_emp_ids or r.employee_id.id in busy_other_ids:
                continue
            vals.append({
                'assignment_id': self.id,
                'employee_id': r.employee_id.id,
                'role_id': (r.role_id or r.employee_id.fp_plant_role_id).id or False,
            })
            existing_emp_ids.add(r.employee_id.id)
        if not vals:
            raise UserError(self.env._(
                "No available rostered workers found with default line %s for this date and shift.",
                self.line_id.display_name,
            ))
        self.env['fp.line.assignment.line'].create(vals)
        return True

    def action_confirm(self):
        for rec in self:
            if not rec.crew_ids:
                raise UserError(self.env._("Add at least one employee to the crew before confirming."))
        self.write({'state': 'confirmed'})

    def action_done(self):
        self.filtered(lambda r: r.state == 'confirmed').write({'state': 'done'})

    def action_set_draft(self):
        self.write({'state': 'draft'})


class FpLineAssignmentLine(models.Model):
    _name = 'fp.line.assignment.line'
    _description = 'Crew Assignment Worker'
    _order = 'role_id, employee_id, id'

    assignment_id = fields.Many2one(
        'fp.line.assignment',
        required=True,
        ondelete='cascade',
    )
    date = fields.Date(related='assignment_id.date', store=True, index=True)
    shift_id = fields.Many2one(related='assignment_id.shift_id', store=True, index=True)
    line_id = fields.Many2one(related='assignment_id.line_id', store=True, index=True)
    assignment_state = fields.Selection(related='assignment_id.state', store=True)
    company_id = fields.Many2one(related='assignment_id.company_id', store=True)
    employee_id = fields.Many2one(
        'hr.employee',
        required=True,
        check_company=True,
    )
    role_id = fields.Many2one(
        'fp.plant.role',
        string='Plant Role',
    )
    roster_state = fields.Selection([
        ('published', 'Published'),
        ('draft', 'Draft'),
        ('leave', 'Leave'),
        ('not_scheduled', 'Not Scheduled'),
    ], string='Shift Status', compute='_compute_roster_state')
    cert_status = fields.Selection([
        ('ok', 'Valid'),
        ('missing', 'Missing'),
        ('expired', 'Expired'),
        ('na', 'N/A'),
    ], string='Certification Status', compute='_compute_cert_status')
    hygiene_status = fields.Selection([
        ('cleared', 'Cleared'),
        ('draft', 'To Do'),
        ('missed', 'Missed'),
        ('not_cleared', 'Not Cleared'),
        ('na', 'N/A'),
    ], compute='_compute_hygiene_status')
    note = fields.Char()

    _assignment_employee_uniq = models.Constraint(
        'unique(assignment_id, employee_id)',
        "This employee is already assigned to this crew.",
    )

    @api.depends('employee_id', 'date', 'shift_id', 'company_id')
    def _compute_roster_state(self):
        Roster = self.env['fp.shift.roster']
        for rec in self:
            if not (rec.employee_id and rec.date and rec.shift_id):
                rec.roster_state = 'not_scheduled'
                continue
            entry = Roster.search([
                ('employee_id', '=', rec.employee_id.id),
                ('date', '=', rec.date),
                ('shift_id', '=', rec.shift_id.id),
                ('company_id', '=', rec.company_id.id),
            ], limit=1)
            rec.roster_state = entry.state if entry else 'not_scheduled'

    @api.depends('employee_id', 'role_id', 'date', 'role_id.required_certification_ids')
    def _compute_cert_status(self):
        for rec in self:
            if not (rec.employee_id and rec.role_id and rec.role_id.required_certification_ids):
                rec.cert_status = 'na'
                continue
            issues = rec.role_id._fp_check_employee_certs(rec.employee_id, rec.date)
            if not issues:
                rec.cert_status = 'ok'
            elif any(status == 'expired' for _name, status in issues):
                rec.cert_status = 'expired'
            else:
                rec.cert_status = 'missing'

    @api.depends('employee_id', 'date', 'shift_id', 'company_id')
    def _compute_hygiene_status(self):
        if 'fp.prework.check' not in self.env:
            for rec in self:
                rec.hygiene_status = 'na'
            return
        Prework = self.env['fp.prework.check'].sudo()
        for rec in self:
            emp = rec.employee_id
            if not (emp and rec.date and rec.shift_id):
                rec.hygiene_status = 'na'
                continue
            if not getattr(emp, 'fp_prework_required', False):
                rec.hygiene_status = 'na'
                continue
            emp_id = emp._origin.id or emp.id
            shift_id = rec.shift_id._origin.id or rec.shift_id.id
            check = Prework.search([
                ('employee_id', '=', emp_id),
                ('date', '=', rec.date),
                ('shift_id', '=', shift_id),
                ('company_id', '=', rec.company_id.id),
            ], limit=1)
            rec.hygiene_status = check.state if check else 'draft'

    @api.onchange('employee_id')
    def _onchange_employee_id(self):
        if not self.employee_id:
            return
        entry = False
        if self.date and self.shift_id:
            entry = self.env['fp.shift.roster'].search([
                ('employee_id', '=', self.employee_id.id),
                ('date', '=', self.date),
                ('shift_id', '=', self.shift_id.id),
                ('company_id', '=', self.company_id.id),
            ], limit=1)
        if entry and entry.role_id:
            self.role_id = entry.role_id
        elif self.employee_id.fp_plant_role_id:
            self.role_id = self.employee_id.fp_plant_role_id

    @api.constrains('employee_id', 'date', 'shift_id')
    def _check_employee_eligible_and_available(self):
        Roster = self.env['fp.shift.roster']
        for rec in self:
            if not rec.employee_id.fp_floor_eligible:
                raise ValidationError(self.env._(
                    "%(employee)s is not eligible for floor work.",
                    employee=rec.employee_id.display_name,
                ))
            # Block if marked Leave on this date & shift
            off_entry = Roster.search([
                ('employee_id', '=', rec.employee_id.id),
                ('date', '=', rec.date),
                ('shift_id', '=', rec.shift_id.id),
                ('company_id', '=', rec.company_id.id),
                ('state', '=', 'leave'),
            ], limit=1)
            if off_entry:
                label = dict(Roster._fields['state'].selection).get(off_entry.state, off_entry.state)
                raise ValidationError(self.env._(
                    "%(employee)s is marked as '%(status)s' on %(date)s (%(shift)s) and cannot be assigned to a line.",
                    employee=rec.employee_id.display_name,
                    status=label,
                    date=rec.date,
                    shift=rec.shift_id.display_name,
                ))
            # Block if on approved Time Off (hr.leave) on this date
            approved_leave = self.env['hr.leave'].sudo().search([
                ('employee_id', '=', rec.employee_id.id),
                ('state', '=', 'validate'),
                ('request_date_from', '<=', rec.date),
                ('request_date_to', '>=', rec.date),
            ], limit=1)
            if approved_leave:
                raise ValidationError(self.env._(
                    "%(employee)s has approved Time Off (%(leave_type)s) on %(date)s and cannot be assigned to a line.",
                    employee=rec.employee_id.display_name,
                    leave_type=approved_leave.holiday_status_id.name or self.env._('Time Off'),
                    date=rec.date,
                ))
            # Block double-booking on another production line for the same date & shift
            other = self.search([
                ('id', '!=', rec.id),
                ('employee_id', '=', rec.employee_id.id),
                ('date', '=', rec.date),
                ('shift_id', '=', rec.shift_id.id),
                ('company_id', '=', rec.company_id.id),
            ], limit=1)
            if other:
                raise ValidationError(self.env._(
                    "%(employee)s is already assigned to %(line)s on %(date)s (%(shift)s).",
                    employee=rec.employee_id.display_name,
                    line=other.line_id.display_name,
                    date=rec.date,
                    shift=rec.shift_id.display_name,
                ))

