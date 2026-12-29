# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

import pytz

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError


class FpShiftRoster(models.Model):
    """Weekly shift schedule: one employee, one date, one shift, one role."""

    _name = 'fp.shift.roster'
    _inherit = ['mail.thread', 'fp.audit.mixin']
    _description = 'Shift Roster'
    _order = 'date desc, shift_id, employee_id, id'
    _check_company_auto = True
    _fp_audit_fields = ('employee_id', 'date', 'shift_id', 'role_id', 'state', 'hours', 'note')

    name = fields.Char(compute='_compute_name', store=True)
    employee_id = fields.Many2one(
        'hr.employee',
        required=True,
        index=True,
        tracking=True,
        check_company=True,
    )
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
    role_id = fields.Many2one(
        'fp.plant.role',
        string='Plant Role',
        index=True,
        tracking=True,
        domain="['|', ('company_id', '=', False), ('company_id', '=', company_id)]",
    )
    color = fields.Integer(related='role_id.color', string='Color')
    start_datetime = fields.Datetime(compute='_compute_window', store=True, index=True)
    end_datetime = fields.Datetime(compute='_compute_window', store=True)
    hours = fields.Float(
        compute='_compute_hours',
        store=True,
        help="Auto-filled from shift duration for Draft/Published shifts; 0 for Leave.",
    )
    state = fields.Selection([
        ('draft', 'Draft'),
        ('published', 'Published'),
        ('leave', 'Leave'),
    ], string='Status', default='draft', required=True, index=True, tracking=True)
    leave_reason = fields.Text(
        tracking=True,
        help="Reason entered when this shift was marked as Leave.",
    )
    hr_leave_id = fields.Many2one(
        'hr.leave',
        string='Time Off Request',
        readonly=True,
        ondelete='set null',
        copy=False,
        help="Linked Time Off request when this shift was automatically marked as Leave.",
    )
    company_id = fields.Many2one(
        'res.company',
        required=True,
        index=True,
        default=lambda self: self.env.company,
    )
    cert_warning = fields.Text(
        string='Certification Warning',
        compute='_compute_cert_warning',
    )
    leave_warning = fields.Text(
        string='Pending Time Off Warning',
        compute='_compute_leave_warning',
    )
    contract_warning = fields.Text(
        compute='_compute_contract_warning',
    )
    employee_type_id = fields.Many2one(
        'hr.contract.type',
        compute='_compute_employment_info',
    )
    agency_id = fields.Many2one(
        'res.partner',
        string='Staffing Agency',
        compute='_compute_employment_info',
    )
    is_temporary = fields.Boolean(
        string='Temporary Staff',
        compute='_compute_employment_info',
    )
    line_id = fields.Many2one(
        'mrp.workcenter',
        string='Production Line',
        compute='_compute_line_id',
        help="Production line this employee is assigned to for this date and shift.",
    )
    stage_count = fields.Integer(
        string='Operations',
        compute='_compute_stage_count',
    )
    labour_time_ids = fields.One2many(
        'fp.labour.time',
        string='Operation Time',
        compute='_compute_operation_labour',
    )
    timer_start = fields.Datetime(
        string='Timer Started',
        compute='_compute_operation_labour',
    )
    worked_hours = fields.Float(
        compute='_compute_operation_labour',
        help="Total operation hours worked on this shift (live from Operations).",
    )
    note = fields.Char()

    @api.depends('employee_id.name', 'date', 'shift_id.name', 'state')
    def _compute_name(self):
        for rec in self:
            emp = rec.employee_id.name or ''
            day = rec.date or ''
            if rec.state == 'leave':
                rec.name = f"{emp} - {day} (Leave)"
            else:
                shift = rec.shift_id.name or ''
                rec.name = f"{emp} - {day} ({shift})"

    @api.depends('date', 'shift_id', 'shift_id.start_time', 'shift_id.end_time', 'shift_id.net_hours')
    def _compute_window(self):
        tz = pytz.timezone(self.env.user.tz or 'UTC')
        for rec in self:
            if rec.date and rec.shift_id:
                start_dt, end_dt = rec.shift_id._fp_shift_window(rec.date, tz=tz)
                rec.start_datetime = start_dt
                rec.end_datetime = end_dt
            else:
                rec.start_datetime = False
                rec.end_datetime = False

    @api.depends('state', 'shift_id.net_hours')
    def _compute_hours(self):
        for rec in self:
            if rec.state in ('draft', 'published') and rec.shift_id:
                rec.hours = rec.shift_id.net_hours
            else:
                rec.hours = 0.0

    @api.depends('employee_id', 'role_id', 'date', 'state', 'role_id.required_certification_ids')
    def _compute_cert_warning(self):
        for rec in self:
            if rec.state not in ('draft', 'published') or not (rec.employee_id and rec.role_id):
                rec.cert_warning = False
                continue
            issues = rec.role_id._fp_check_employee_certs(rec.employee_id, rec.date)
            if issues:
                details = ', '.join(
                    self.env._("%(cert)s (%(status)s)", cert=name, status=status.title())
                    for name, status in issues
                )
                rec.cert_warning = self.env._(
                    "Certification issue for %(role)s on %(date)s: %(details)s.",
                    role=rec.role_id.display_name,
                    date=rec.date,
                    details=details,
                )
            else:
                rec.cert_warning = False

    @api.depends('employee_id')
    def _compute_employment_info(self):
        for rec in self:
            if rec.employee_id:
                emp_sudo = rec.employee_id.sudo()
                rec.employee_type_id = emp_sudo.contract_type_id
                rec.agency_id = emp_sudo.fp_agency_id
                rec.is_temporary = bool(emp_sudo.contract_type_id.fp_is_temporary)
            else:
                rec.employee_type_id = False
                rec.agency_id = False
                rec.is_temporary = False

    @api.depends('employee_id', 'date', 'state')
    def _compute_contract_warning(self):
        for rec in self:
            if rec.state not in ('draft', 'published') or not (rec.employee_id and rec.date):
                rec.contract_warning = False
                continue
            rec.contract_warning = rec.employee_id._fp_check_contract(rec.date)

    @api.depends('employee_id', 'date', 'state')
    def _compute_leave_warning(self):
        Leave = self.env['hr.leave'].sudo()
        for rec in self:
            if rec.state not in ('draft', 'published') or not (rec.employee_id and rec.date):
                rec.leave_warning = False
                continue
            pending = Leave.search([
                ('employee_id', '=', rec.employee_id.id),
                ('state', 'in', ('confirm', 'validate1')),
                ('request_date_from', '<=', rec.date),
                ('request_date_to', '>=', rec.date),
            ], limit=1)
            if pending:
                leave_type = pending.holiday_status_id.name or self.env._('Time Off')
                rec.leave_warning = self.env._(
                    "Pending Time Off request waiting for approval: %(leave_type)s (%(date)s).",
                    leave_type=leave_type,
                    date=rec.date,
                )
            else:
                rec.leave_warning = False

    @api.depends('employee_id', 'date', 'shift_id', 'company_id')
    def _compute_line_id(self):
        LineCrew = self.env['fp.line.assignment.line'].sudo()
        for rec in self:
            if not (rec.employee_id and rec.date and rec.shift_id):
                rec.line_id = False
                continue
            crew = LineCrew.search([
                ('employee_id', '=', rec.employee_id.id),
                ('date', '=', rec.date),
                ('shift_id', '=', rec.shift_id.id),
                ('company_id', '=', rec.company_id.id),
            ], limit=1)
            rec.line_id = crew.assignment_id.line_id if crew else False

    def _fp_get_line_stages(self):
        self.ensure_one()
        if not self.line_id or self.state == 'leave':
            return self.env['fp.process.stage']
        domain = [
            ('workcenter_id', '=', self.line_id.id),
            ('state', '=', 'in_progress'),
            ('order_id.state', 'in', ('confirmed', 'progress', 'to_close')),
        ]
        if self.shift_id:
            domain.extend([
                '|',
                ('order_id.fp_work_shift_id', '=', self.shift_id.id),
                ('order_id.fp_work_shift_id', '=', False),
            ])
        return self.env['fp.process.stage'].sudo().search(domain)

    @api.depends('line_id', 'shift_id', 'state')
    def _compute_stage_count(self):
        for rec in self:
            rec.stage_count = len(rec._fp_get_line_stages())

    @api.depends('employee_id', 'date', 'shift_id', 'company_id')
    def _compute_operation_labour(self):
        Labour = self.env['fp.labour.time'].sudo()
        for rec in self:
            if not (rec.employee_id and rec.date and rec.shift_id):
                rec.labour_time_ids = Labour
                rec.worked_hours = 0.0
                rec.timer_start = False
                continue
            rows = Labour.search([
                ('employee_id', '=', rec.employee_id.id),
                ('date', '=', rec.date),
                ('shift_id', '=', rec.shift_id.id),
                ('company_id', '=', rec.company_id.id),
            ])
            running = rows.filtered('timer_start')[:1]
            rec.labour_time_ids = rows
            rec.worked_hours = sum(rows.mapped('hours'))
            rec.timer_start = running.timer_start if running else False

    def action_open_stage_kanban(self):
        self.ensure_one()
        stages = self._fp_get_line_stages()
        Labour = self.env['fp.labour.time'].sudo()
        existing = {
            row.stage_id.id: row.id
            for row in Labour.search([
                ('employee_id', '=', self.employee_id.id),
                ('date', '=', self.date),
                ('shift_id', '=', self.shift_id.id),
                ('stage_id', 'in', stages.ids),
            ])
        }
        vals = []
        for stage in stages:
            if stage.id in existing:
                continue
            vals.append({
                'date': self.date,
                'shift_id': self.shift_id.id,
                'line_id': self.line_id.id,
                'order_id': stage.order_id.id,
                'stage_id': stage.id,
                'employee_id': self.employee_id.id,
                'role_id': (self.role_id or self.employee_id.fp_plant_role_id).id or False,
                'hours': 0.0,
                'company_id': self.company_id.id,
            })
        if vals:
            Labour.create(vals)
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._('Operations - %s', self.line_id.display_name),
            'res_model': 'fp.labour.time',
            'view_mode': 'kanban,list,form',
            'domain': [
                ('employee_id', '=', self.employee_id.id),
                ('date', '=', self.date),
                ('shift_id', '=', self.shift_id.id),
                ('line_id', '=', self.line_id.id),
                ('stage_id', '!=', False),
            ],
            'context': {
                'create': 0,
                'search_default_in_progress': 1,
                'default_employee_id': self.employee_id.id,
                'default_date': self.date,
                'default_shift_id': self.shift_id.id,
                'default_line_id': self.line_id.id,
            },
        }

    @api.onchange('employee_id')
    def _onchange_employee_id(self):
        if self.employee_id:
            if self.employee_id.fp_shift_id:
                self.shift_id = self.employee_id.fp_shift_id
            if self.employee_id.fp_plant_role_id:
                self.role_id = self.employee_id.fp_plant_role_id

    @api.constrains('employee_id', 'state')
    def _check_floor_eligible(self):
        for rec in self:
            if rec.state in ('draft', 'published') and not rec.employee_id.fp_floor_eligible:
                raise ValidationError(self.env._(
                    "%(employee)s is not eligible for floor work. "
                    "Enable 'Eligible for Floor Work' on the employee's Planning / Food Safety tab or mark them Leave.",
                    employee=rec.employee_id.display_name,
                ))

    @api.constrains('employee_id', 'date', 'state')
    def _check_approved_time_off(self):
        Leave = self.env['hr.leave'].sudo()
        for rec in self:
            if rec.state not in ('draft', 'published') or not (rec.employee_id and rec.date):
                continue
            approved = Leave.search([
                ('employee_id', '=', rec.employee_id.id),
                ('state', '=', 'validate'),
                ('request_date_from', '<=', rec.date),
                ('request_date_to', '>=', rec.date),
            ], limit=1)
            if approved:
                leave_type = approved.holiday_status_id.name or self.env._('Time Off')
                raise ValidationError(self.env._(
                    "%(employee)s has approved Time Off (%(leave_type)s) on %(date)s and cannot be scheduled for a shift.",
                    employee=rec.employee_id.display_name,
                    leave_type=leave_type,
                    date=rec.date,
                ))

    @api.constrains('employee_id', 'date', 'shift_id', 'state', 'start_datetime', 'end_datetime')
    def _check_no_overlap(self):
        active_recs = self.filtered(
            lambda r: r.state in ('draft', 'published') and r.start_datetime and r.end_datetime
        )
        for rec in active_recs:
            # Check nearby days (handles overnight shifts crossing midnight)
            overlap = self.search([
                ('id', '!=', rec.id),
                ('employee_id', '=', rec.employee_id.id),
                ('state', 'in', ('draft', 'published')),
                ('date', '>=', rec.date - timedelta(days=1)),
                ('date', '<=', rec.date + timedelta(days=1)),
                ('start_datetime', '<', rec.end_datetime),
                ('end_datetime', '>', rec.start_datetime),
            ], limit=1)
            if overlap:
                raise ValidationError(self.env._(
                    "Overlapping shift for %(employee)s: %(shift1)s on %(date1)s overlaps "
                    "with %(shift2)s on %(date2)s.",
                    employee=rec.employee_id.display_name,
                    shift1=rec.shift_id.display_name,
                    date1=rec.date,
                    shift2=overlap.shift_id.display_name,
                    date2=overlap.date,
                ))

    def action_publish(self):
        drafts = self.filtered(lambda r: r.state == 'draft')
        if not drafts:
            raise UserError(self.env._("Select at least one Draft roster entry to publish."))
        drafts.write({'state': 'published'})

    def action_set_draft(self):
        self.write({'state': 'draft', 'leave_reason': False, 'hr_leave_id': False})

    @api.model
    def action_publish_range(self, date_from, date_to):
        """Publish all Draft roster entries within the given date range."""
        if not (
            self.env.user.has_group('fp_planning.group_fp_planning_supervisor')
            or self.env.user.has_group('fp_base.group_fp_manager')
            or self.env.user.has_group('base.group_system')
        ):
            raise UserError(self.env._("Only Shift Supervisors or Managers can publish shifts."))
        drafts = self.search([
            ('company_id', '=', self.env.company.id),
            ('date', '>=', date_from),
            ('date', '<=', date_to),
            ('state', '=', 'draft'),
        ])
        count = len(drafts)
        if count:
            drafts.write({'state': 'published'})
        return count

