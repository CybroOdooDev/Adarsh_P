# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from dateutil.relativedelta import relativedelta

from odoo import api, fields, models
from odoo.exceptions import UserError


class FpTrainingPlan(models.Model):
    """Reusable training plan / topic (e.g., New Mixer Operation, Fire Drill, GMP Refresher)."""

    _name = 'fp.training.plan'
    _description = 'Training Plan'
    _order = 'name'
    _check_company_auto = True

    name = fields.Char(string='Training Plan', required=True, index=True)
    active = fields.Boolean(default=True)
    frequency_months = fields.Integer(
        string='Repeat Every (Months)',
        default=0,
        help="How often this training is typically repeated. Leave 0 for one-time or ad-hoc topics.",
    )
    description = fields.Text(string='Topics / Description')
    session_ids = fields.One2many('fp.training.session', 'plan_id', string='Sessions')
    session_count = fields.Integer(compute='_compute_session_count')
    company_id = fields.Many2one(
        'res.company',
        default=lambda self: self.env.company,
        index=True,
    )

    @api.depends('session_ids')
    def _compute_session_count(self):
        for rec in self:
            rec.session_count = len(rec.session_ids)

    def action_view_sessions(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._('Training Sessions - %s', self.name),
            'res_model': 'fp.training.session',
            'view_mode': 'list,calendar,form',
            'domain': [('plan_id', '=', self.id)],
            'context': {'default_plan_id': self.id, 'default_name': self.name},
        }


class FpTrainingSession(models.Model):
    """A scheduled or completed training session with attendees and results."""

    _name = 'fp.training.session'
    _inherit = ['mail.thread']
    _description = 'Training Session'
    _order = 'date desc, id desc'
    _check_company_auto = True

    name = fields.Char(string='Session Title', required=True, tracking=True)
    plan_id = fields.Many2one(
        'fp.training.plan',
        string='Training Plan',
        ondelete='set null',
        index=True,
        tracking=True,
        help="Optional reusable plan. Leave blank for a one-off or random training session.",
    )
    date = fields.Date(
        required=True,
        default=fields.Date.context_today,
        index=True,
        tracking=True,
    )
    duration = fields.Float(
        string='Duration (Hours)',
        default=1.0,
    )
    trainer_id = fields.Many2one(
        'res.users',
        tracking=True,
        default=lambda self: self.env.user,
    )
    line_id = fields.Many2one(
        'mrp.workcenter',
        string='Production Line',
        check_company=True,
        help="Optional line where the training takes place (e.g., new machine demo).",
    )
    location = fields.Char(help="e.g., Training Room, Shop Floor")
    notes = fields.Text(string='Notes / Topics Covered')
    state = fields.Selection(
        [
            ('draft', 'Draft'),
            ('scheduled', 'Scheduled'),
            ('done', 'Done'),
            ('cancelled', 'Cancelled'),
        ],
        default='draft',
        required=True,
        tracking=True,
        index=True,
    )
    attendee_ids = fields.One2many('fp.training.attendee', 'session_id', string='Attendees')
    attendee_count = fields.Integer(string='Total', compute='_compute_attendee_stats', store=True)
    attended_count = fields.Integer(string='Attended', compute='_compute_attendee_stats', store=True)
    completed_count = fields.Integer(string='Completed', compute='_compute_attendee_stats', store=True)
    company_id = fields.Many2one(
        'res.company',
        required=True,
        default=lambda self: self.env.company,
        index=True,
    )

    @api.depends('attendee_ids.attendance', 'attendee_ids.completed')
    def _compute_attendee_stats(self):
        for rec in self:
            rec.attendee_count = len(rec.attendee_ids)
            rec.attended_count = len(rec.attendee_ids.filtered(lambda a: a.attendance == 'attended'))
            rec.completed_count = len(rec.attendee_ids.filtered(lambda a: a.completed))

    @api.onchange('plan_id')
    def _onchange_plan_id(self):
        if self.plan_id:
            if not self.name:
                self.name = self.plan_id.name
            if not self.notes and self.plan_id.description:
                self.notes = self.plan_id.description

    def action_schedule(self):
        for rec in self:
            if rec.state != 'draft':
                continue
            rec.state = 'scheduled'
        return True

    def action_mark_all_completed(self):
        for rec in self:
            rec.attendee_ids.filtered(lambda a: a.attendance == 'attended').write({'completed': True})
        return True

    def action_done(self):
        for rec in self:
            if rec.state not in ('draft', 'scheduled'):
                continue
            if not rec.attendee_ids:
                raise UserError(self.env._("Add at least one attendee before marking '%s' as Done.", rec.name))
            incomplete = rec.attendee_ids.filtered(lambda a: a.attendance == 'attended' and not a.completed)
            if incomplete:
                names = ', '.join(incomplete.mapped('employee_id.name'))
                raise UserError(self.env._(
                    "Mark all attended employees as Completed before finishing '%(session)s': %(names)s",
                    session=rec.name, names=names,
                ))
            rec.state = 'done'
            if rec.plan_id and rec.plan_id.frequency_months > 0:
                next_date = rec.date + relativedelta(months=rec.plan_id.frequency_months)
                exists = self.search_count([
                    ('plan_id', '=', rec.plan_id.id),
                    ('date', '=', next_date),
                    ('state', 'in', ('draft', 'scheduled')),
                ])
                if not exists:
                    next_session = self.create({
                        'name': rec.name,
                        'plan_id': rec.plan_id.id,
                        'date': next_date,
                        'duration': rec.duration,
                        'trainer_id': rec.trainer_id.id,
                        'line_id': rec.line_id.id,
                        'location': rec.location,
                        'notes': rec.notes,
                        'company_id': rec.company_id.id,
                        'state': 'draft',
                    })
                    rec.message_post(body=self.env._(
                        "Next recurring session '%(name)s' created as Draft for %(date)s.",
                        name=next_session.name, date=next_date,
                    ))
        return True

    def action_cancel(self):
        for rec in self:
            if rec.state == 'done':
                raise UserError(self.env._("Completed session '%s' cannot be cancelled.", rec.name))
            rec.state = 'cancelled'
        return True

    def action_reset_draft(self):
        for rec in self:
            if rec.state == 'done':
                raise UserError(self.env._("Completed session '%s' cannot be reset to Draft.", rec.name))
            rec.state = 'draft'
        return True


class FpTrainingAttendee(models.Model):
    """Attendance and result line for an employee in a training session."""

    _name = 'fp.training.attendee'
    _description = 'Training Session Attendee'
    _order = 'employee_id, id'

    session_id = fields.Many2one(
        'fp.training.session',
        required=True,
        ondelete='cascade',
        index=True,
    )
    employee_id = fields.Many2one(
        'hr.employee',
        required=True,
        index=True,
    )
    role_id = fields.Many2one(
        'fp.plant.role',
        string='Plant Role',
    )
    attendance = fields.Selection(
        [
            ('attended', 'Attended'),
            ('absent', 'Absent'),
        ],
        default='attended',
        required=True,
    )
    completed = fields.Boolean(default=False)
    note = fields.Char()
    company_id = fields.Many2one(related='session_id.company_id', store=True, index=True)

    _unique_session_employee = models.Constraint(
        'UNIQUE(session_id, employee_id)',
        'Each employee can only be added once to the same training session.',
    )

    @api.onchange('employee_id')
    def _onchange_employee_id(self):
        if self.employee_id and not self.role_id and self.employee_id.fp_plant_role_id:
            self.role_id = self.employee_id.fp_plant_role_id

