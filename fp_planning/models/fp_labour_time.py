# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
import pytz

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError


class FpLabourTime(models.Model):
    """Worker-hours logged against a manufacturing order and process stage."""

    _name = 'fp.labour.time'
    _description = 'Labour Time per Order and Stage'
    _order = 'date desc, order_id, stage_id, employee_id, id'
    _check_company_auto = True

    date = fields.Date(
        required=True,
        default=fields.Date.context_today,
        index=True,
    )
    shift_id = fields.Many2one(
        'fp.work.shift',
        index=True,
        domain="['|', ('company_id', '=', False), ('company_id', '=', company_id)]",
    )
    line_id = fields.Many2one(
        'mrp.workcenter',
        string='Production Line',
        index=True,
        check_company=True,
    )
    order_id = fields.Many2one(
        'mrp.production',
        string='Manufacturing Order',
        required=True,
        index=True,
        ondelete='cascade',
        check_company=True,
    )
    stage_id = fields.Many2one(
        'fp.process.stage',
        index=True,
        ondelete='set null',
        domain="[('order_id', '=', order_id)]",
    )
    employee_id = fields.Many2one(
        'hr.employee',
        required=True,
        index=True,
        check_company=True,
    )
    role_id = fields.Many2one(
        'fp.plant.role',
        string='Plant Role',
        index=True,
    )
    hours = fields.Float(
        required=True,
        default=0.0,
        help="Actual worker-hours spent on this order and stage (editable).",
    )
    timer_start = fields.Datetime(
        string='Timer Started',
        readonly=True,
        copy=False,
    )
    is_timer_running = fields.Boolean(
        string='Running',
        compute='_compute_is_timer_running',
    )
    product_id = fields.Many2one(related='order_id.product_id', string='Product')
    stage_state = fields.Selection(related='stage_id.state', string='Operation Status')
    completed_by_id = fields.Many2one(
        related='stage_id.done_by_id',
        string='Completed By',
        store=True,
    )
    completed_on = fields.Datetime(
        related='stage_id.date_end',
        string='Completed On',
        store=True,
    )
    log_ids = fields.One2many(
        'fp.labour.time.log',
        'labour_id',
        string='Time History',
    )
    lot_id = fields.Many2one(
        'stock.lot',
        related='order_id.fp_lot_id',
        string='Batch',
        store=True,
        index=True,
    )
    currency_id = fields.Many2one(
        related='company_id.currency_id',
        store=True,
    )
    hourly_rate = fields.Monetary(
        currency_field='currency_id',
        default=0.0,
        help="Hourly wage rate used to calculate Labour Cost (auto-filled from Employee or Plant Role).",
    )
    cost = fields.Monetary(
        string='Labour Cost',
        currency_field='currency_id',
        compute='_compute_cost',
        store=True,
    )
    cost_line_id = fields.Many2one(
        'fp.cost.line',
        string='Batch Cost Line',
        readonly=True,
        copy=False,
        ondelete='set null',
    )
    employee_type_id = fields.Many2one(
        'hr.contract.type',
        compute='_compute_employee_employment',
        store=True,
        index=True,
    )
    agency_id = fields.Many2one(
        'res.partner',
        string='Staffing Agency',
        compute='_compute_employee_employment',
        store=True,
        index=True,
    )
    is_temporary = fields.Boolean(
        string='Temporary Staff',
        compute='_compute_employee_employment',
        store=True,
        index=True,
    )
    note = fields.Char()
    company_id = fields.Many2one(
        'res.company',
        required=True,
        index=True,
        default=lambda self: self.env.company,
    )

    @api.depends('timer_start')
    def _compute_is_timer_running(self):
        for rec in self:
            rec.is_timer_running = bool(rec.timer_start)

    @api.depends('hours', 'hourly_rate')
    def _compute_cost(self):
        for rec in self:
            rec.cost = round((rec.hours or 0.0) * (rec.hourly_rate or 0.0), 2)

    @api.depends('employee_id', 'employee_id.contract_type_id.fp_is_temporary')
    def _compute_employee_employment(self):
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

    @api.model
    def _fp_resolve_rate(self, employee, role):
        if employee and employee.sudo().fp_hourly_rate:
            return employee.sudo().fp_hourly_rate
        if role and role.sudo().hourly_rate:
            return role.sudo().hourly_rate
        return 0.0

    def _fp_sync_cost_line(self):
        CostLine = self.env['fp.cost.line'].sudo()
        for rec in self:
            lot = rec.lot_id or rec.order_id.fp_lot_id
            if lot and rec.cost > 0:
                stage_label = rec.stage_id.name or rec.order_id.name
                desc = f"{stage_label} — {rec.employee_id.name}"
                if rec.cost_line_id:
                    rec.cost_line_id.write({
                        'name': desc,
                        'res_id': lot.id,
                        'amount': rec.cost,
                        'quantity': rec.hours,
                        'product_id': rec.order_id.product_id.id,
                        'date': rec.date,
                    })
                else:
                    line = CostLine.register(
                        lot,
                        'labour',
                        rec.cost,
                        desc,
                        'fp_planning',
                        product=rec.order_id.product_id,
                        quantity=rec.hours,
                        date=rec.date,
                    )
                    rec.sudo().write({'cost_line_id': line.id})
            elif rec.cost_line_id:
                line = rec.cost_line_id
                rec.sudo().write({'cost_line_id': False})
                line.unlink()

    @api.model_create_multi
    def create(self, vals_list):
        Emp = self.env['hr.employee'].sudo()
        Role = self.env['fp.plant.role'].sudo()
        for vals in vals_list:
            if not vals.get('hourly_rate') and vals.get('employee_id'):
                emp = Emp.browse(vals['employee_id'])
                role = Role.browse(vals['role_id']) if vals.get('role_id') else emp.fp_plant_role_id
                vals['hourly_rate'] = self._fp_resolve_rate(emp, role)
        records = super().create(vals_list)
        records._fp_sync_cost_line()
        return records

    def write(self, vals):
        res = super().write(vals)
        if {'hours', 'hourly_rate', 'order_id', 'stage_id', 'employee_id', 'date'} & set(vals):
            self._fp_sync_cost_line()
        return res

    def unlink(self):
        cost_lines = self.mapped('cost_line_id').sudo()
        res = super().unlink()
        if cost_lines:
            cost_lines.unlink()
        return res

    def _check_timer_permission(self):
        is_supervisor = (
            self.env.user.has_group('fp_planning.group_fp_planning_supervisor')
            or self.env.user.has_group('fp_base.group_fp_manager')
        )
        if is_supervisor:
            return
        for rec in self:
            if rec.employee_id.user_id != self.env.user:
                raise UserError(self.env._("You can only start or pause your own operation timer."))

    def action_start_timer(self):
        self._check_timer_permission()
        now = fields.Datetime.now()
        Labour = self.env['fp.labour.time'].sudo()
        Log = self.env['fp.labour.time.log'].sudo()
        for rec in self:
            if rec.stage_id and rec.stage_id.state != 'in_progress':
                raise UserError(self.env._("Only an In Progress operation can be started."))
            if rec.timer_start:
                continue
            # Auto-pause any other running operation timer for the same employee
            others = Labour.search([
                ('employee_id', '=', rec.employee_id.id),
                ('timer_start', '!=', False),
                ('id', '!=', rec.id),
            ])
            if others:
                others.action_pause_timer()
            Log.create({
                'labour_id': rec.id,
                'date_start': now,
                'user_id': self.env.user.id,
            })
            rec.sudo().write({'timer_start': now})
        return True

    def action_pause_timer(self):
        self._check_timer_permission()
        now = fields.Datetime.now()
        for rec in self:
            if not rec.timer_start:
                continue
            elapsed = max(0.0, (now - rec.timer_start).total_seconds() / 3600.0)
            open_logs = rec.sudo().log_ids.filtered(lambda log: not log.date_end)
            if open_logs:
                open_logs.write({'date_end': now, 'user_id': self.env.user.id})
            else:
                self.env['fp.labour.time.log'].sudo().create({
                    'labour_id': rec.id,
                    'date_start': rec.timer_start,
                    'date_end': now,
                    'user_id': self.env.user.id,
                })
            rec.sudo().write({
                'hours': round((rec.hours or 0.0) + elapsed, 4),
                'timer_start': False,
            })
        return True

    @api.onchange('employee_id')
    def _onchange_employee_id(self):
        if self.employee_id:
            if not self.role_id and self.employee_id.fp_plant_role_id:
                self.role_id = self.employee_id.fp_plant_role_id
            if not self.shift_id and self.employee_id.fp_shift_id:
                self.shift_id = self.employee_id.fp_shift_id
            self.hourly_rate = self._fp_resolve_rate(self.employee_id, self.role_id)

    @api.onchange('role_id')
    def _onchange_role_id(self):
        if self.employee_id or self.role_id:
            self.hourly_rate = self._fp_resolve_rate(self.employee_id, self.role_id)

    @api.onchange('stage_id')
    def _onchange_stage_id(self):
        if self.stage_id:
            if self.stage_id.order_id:
                self.order_id = self.stage_id.order_id
            if self.stage_id.workcenter_id:
                self.line_id = self.stage_id.workcenter_id
            if not self.hours:
                minutes = self.stage_id.duration or self.stage_id.expected_duration
                self.hours = round(minutes / 60.0, 2) if minutes else 0.0

    @api.onchange('order_id')
    def _onchange_order_id(self):
        if self.order_id and not self.line_id and self.order_id.fp_stage_ids:
            self.line_id = self.order_id.fp_stage_ids[:1].workcenter_id


class FpLabourTimeLog(models.Model):
    """Individual Start -> Pause work segment logged on an operation (history)."""

    _name = 'fp.labour.time.log'
    _description = 'Operation Time History'
    _order = 'date_start desc, id desc'

    labour_id = fields.Many2one(
        'fp.labour.time',
        string='Labour Entry',
        required=True,
        ondelete='cascade',
        index=True,
    )
    employee_id = fields.Many2one(related='labour_id.employee_id', store=True)
    date_start = fields.Datetime(string='Start', required=True, default=fields.Datetime.now)
    date_end = fields.Datetime(string='End')
    duration = fields.Float(
        string='Duration (Hours)',
        compute='_compute_duration',
        store=True,
    )
    user_id = fields.Many2one(
        'res.users',
        string='Recorded By',
        default=lambda self: self.env.user,
    )
    note = fields.Char()
    company_id = fields.Many2one(related='labour_id.company_id', store=True, index=True)

    @api.depends('date_start', 'date_end')
    def _compute_duration(self):
        for rec in self:
            if rec.date_start and rec.date_end and rec.date_end > rec.date_start:
                rec.duration = (rec.date_end - rec.date_start).total_seconds() / 3600.0
            else:
                rec.duration = 0.0

    @api.constrains('date_start', 'date_end')
    def _check_dates(self):
        for rec in self:
            if rec.date_start and rec.date_end and rec.date_end < rec.date_start:
                raise ValidationError(self.env._("End time cannot be earlier than Start time."))


class FpProcessStage(models.Model):
    _inherit = 'fp.process.stage'

    labour_time_ids = fields.One2many('fp.labour.time', 'stage_id')
    labour_hours = fields.Float(
        compute='_compute_labour_hours',
    )

    @api.depends('labour_time_ids.hours')
    def _compute_labour_hours(self):
        for stage in self:
            stage.labour_hours = sum(stage.labour_time_ids.mapped('hours'))

    def _fp_create_labour_from_crew(self):
        """Create labour time rows from the active line crew using stage duration."""
        Labour = self.env['fp.labour.time'].sudo()
        Assignment = self.env['fp.line.assignment'].sudo()
        tz = pytz.timezone(self.env.user.tz or 'UTC')
        created = Labour
        for stage in self:
            if not stage.workcenter_id:
                continue
            ref_dt = stage.date_start or fields.Datetime.now()
            mo_shift = stage.order_id.fp_work_shift_id
            if mo_shift:
                shift, day = mo_shift, fields.Date.context_today(self)
            else:
                shift, day = self.env['fp.work.shift']._fp_current(now=ref_dt, tz=tz)
            domain = [
                ('line_id', '=', stage.workcenter_id.id),
                ('date', '=', day),
                ('company_id', '=', stage.company_id.id),
                ('state', 'in', ('confirmed', 'done')),
            ]
            if shift:
                domain.append(('shift_id', '=', shift.id))
            assignment = Assignment.search(domain, limit=1)
            if not assignment or not assignment.crew_ids:
                continue
            minutes = stage.duration or stage.expected_duration
            hours = round(minutes / 60.0, 4) if minutes else 0.0
            existing = Labour.search([
                ('order_id', '=', stage.order_id.id),
                ('stage_id', '=', stage.id),
            ])
            running = existing.filtered('timer_start')
            if running:
                running.action_pause_timer()
            existing_emp_ids = set(existing.mapped('employee_id').ids)
            vals = []
            for member in assignment.crew_ids:
                if member.employee_id.id in existing_emp_ids:
                    continue
                vals.append({
                    'date': assignment.date,
                    'shift_id': assignment.shift_id.id,
                    'line_id': stage.workcenter_id.id,
                    'order_id': stage.order_id.id,
                    'stage_id': stage.id,
                    'employee_id': member.employee_id.id,
                    'role_id': (member.role_id or member.employee_id.fp_plant_role_id).id or False,
                    'hours': hours,
                    'company_id': stage.company_id.id,
                })
                existing_emp_ids.add(member.employee_id.id)
            if vals:
                created |= Labour.create(vals)
        return created

    def action_complete(self):
        res = super().action_complete()
        self.filtered(lambda s: s.state == 'done')._fp_create_labour_from_crew()
        return res

    def action_view_labour_time(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._('Labour Time - %s', self.display_name),
            'res_model': 'fp.labour.time',
            'view_mode': 'list,form,pivot',
            'domain': [('stage_id', '=', self.id)],
            'context': {
                'default_order_id': self.order_id.id,
                'default_stage_id': self.id,
                'default_line_id': self.workcenter_id.id,
            },
        }


class MrpProduction(models.Model):
    _inherit = 'mrp.production'

    fp_work_shift_id = fields.Many2one(
        'fp.work.shift',
        string='Shift',
        index=True,
        tracking=True,
        default=lambda self: self._fp_default_work_shift(),
        domain="['|', ('company_id', '=', False), ('company_id', '=', company_id)]",
        help="Work shift running this order. Auto-filled from the current clock shift; "
             "can be changed manually.",
    )
    fp_currency_id = fields.Many2one(related='company_id.currency_id')
    fp_labour_time_ids = fields.One2many('fp.labour.time', 'order_id', string='Labour Time')
    fp_labour_hours = fields.Float(
        string='Labour Hours',
        compute='_compute_fp_labour_hours',
    )
    fp_labour_cost = fields.Monetary(
        string='Labour Cost',
        currency_field='fp_currency_id',
        compute='_compute_fp_labour_hours',
    )
    fp_crew_count = fields.Integer(
        string='Scheduled Crew',
        compute='_compute_fp_crew_count',
        help="Number of crew members assigned or published for this Production Line, Shift, and Date.",
    )

    @api.model
    def _fp_default_work_shift(self):
        tz = pytz.timezone(self.env.user.tz or 'UTC')
        shift, _day = self.env['fp.work.shift'].sudo()._fp_current(tz=tz)
        return shift.id if shift else False

    @api.onchange('fp_stage_ids')
    def _onchange_fp_stage_ids_set_work_shift(self):
        if self.fp_stage_ids and not self.fp_work_shift_id:
            self.fp_work_shift_id = self._fp_default_work_shift()

    @api.depends('fp_labour_time_ids.hours', 'fp_labour_time_ids.cost')
    def _compute_fp_labour_hours(self):
        for order in self:
            order.fp_labour_hours = sum(order.fp_labour_time_ids.mapped('hours'))
            order.fp_labour_cost = sum(order.fp_labour_time_ids.mapped('cost'))

    def action_view_fp_labour_time(self):
        self.ensure_one()
        default_line = self.fp_stage_ids[:1].workcenter_id
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._('Labour Time - %s', self.name),
            'res_model': 'fp.labour.time',
            'view_mode': 'list,form,pivot',
            'domain': [('order_id', '=', self.id)],
            'context': {
                'default_order_id': self.id,
                'default_line_id': default_line.id if default_line else False,
            },
        }

    @api.depends('fp_stage_ids.workcenter_id', 'fp_work_shift_id', 'date_start', 'company_id')
    def _compute_fp_crew_count(self):
        Assignment = self.env['fp.line.assignment'].sudo()
        Roster = self.env['fp.shift.roster'].sudo()
        tz = pytz.timezone(self.env.user.tz or 'UTC')
        today = fields.Date.context_today(self)
        for order in self:
            lines = order.fp_stage_ids.mapped('workcenter_id')
            if not lines:
                order.fp_crew_count = 0
                continue
            target_date = today
            if order.date_start:
                dt = pytz.utc.localize(order.date_start).astimezone(tz)
                target_date = dt.date()
            domain = [
                ('line_id', 'in', lines.ids),
                ('date', '=', target_date),
                ('company_id', '=', order.company_id.id),
                ('state', 'in', ('confirmed', 'done')),
            ]
            if order.fp_work_shift_id:
                domain.append(('shift_id', '=', order.fp_work_shift_id.id))
            assignments = Assignment.search(domain)
            if assignments:
                order.fp_crew_count = len(assignments.mapped('crew_ids.employee_id'))
            else:
                roster_domain = [
                    ('date', '=', target_date),
                    ('company_id', '=', order.company_id.id),
                    ('state', '=', 'published'),
                    ('employee_id.fp_production_line_id', 'in', lines.ids),
                ]
                if order.fp_work_shift_id:
                    roster_domain.append(('shift_id', '=', order.fp_work_shift_id.id))
                order.fp_crew_count = Roster.search_count(roster_domain)


class MrpWorkcenter(models.Model):
    _inherit = 'mrp.workcenter'

    fp_shift_ids = fields.Many2many(
        'fp.work.shift',
        string='Operating Shifts',
        domain="['|', ('company_id', '=', False), ('company_id', '=', company_id)]",
        help="Plant work shifts during which this production line operates.",
    )

