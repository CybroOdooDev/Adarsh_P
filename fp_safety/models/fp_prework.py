# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
"""Pre-work checklists.

Every worker who must be cleared before work completes the pre-work checklist of the shift
(hand wash, clean uniform, no jewellery, health declaration...). Submitting it clears the
worker, or marks them Not Cleared when a critical item is not confirmed. Workers who have not
completed it shortly after the shift starts are marked Missed. In both cases the supervisor
gets a to-do. Nothing is blocked: this is a flag and alert register.
"""
from datetime import datetime, time, timedelta

import pytz

from odoo import Command, api, fields, models
from odoo.exceptions import UserError, ValidationError


def _default_plant(model):
    return model.env['stock.warehouse'].search([('company_id', '=', model.env.company.id)], limit=1)


class FpPreworkChecklist(models.Model):
    _name = 'fp.prework.checklist'
    _description = 'Pre-work Checklist'
    _order = 'sequence, id'

    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    department_ids = fields.Many2many(
        'hr.department', string='Departments',
        help="Departments whose workers use this checklist. Leave empty for every department.")
    plant_ids = fields.Many2many(
        'stock.warehouse', string='Plants', help="Leave empty for every plant.")
    item_ids = fields.One2many('fp.prework.checklist.item', 'checklist_id', string='Items', copy=True)
    item_count = fields.Integer(compute='_compute_item_count')
    note = fields.Text(help="Instructions shown to the worker.")
    company_id = fields.Many2one('res.company', required=True, index=True, default=lambda self: self.env.company)

    @api.depends('item_ids')
    def _compute_item_count(self):
        for checklist in self:
            checklist.item_count = len(checklist.item_ids)

    @api.model
    def _fp_for(self, employee, plant):
        """The checklist a worker uses: one for their department and plant first, then the
        general ones."""
        checklists = self.search([('company_id', '=', (employee.company_id or self.env.company).id)])
        department = employee.department_id
        candidates = checklists.filtered(
            lambda c: (not c.department_ids or department in c.department_ids)
            and (not c.plant_ids or plant in c.plant_ids))
        if not candidates:
            return self.browse()
        return max(candidates, key=lambda c: (bool(c.department_ids), bool(c.plant_ids), -c.sequence, -c.id))


class FpPreworkChecklistItem(models.Model):
    _name = 'fp.prework.checklist.item'
    _description = 'Pre-work Checklist Item'
    _order = 'sequence, id'

    checklist_id = fields.Many2one('fp.prework.checklist', required=True, index=True, ondelete='cascade')
    sequence = fields.Integer(default=10)
    name = fields.Char(string='Item', required=True, translate=True,
                       help="What the worker confirms, for example: Hands washed and sanitised.")
    description = fields.Char(help="Extra guidance shown next to the item.")
    critical = fields.Boolean(
        default=True,
        help="A worker who cannot confirm a critical item is not cleared for work.")


class FpPreworkCheck(models.Model):
    _name = 'fp.prework.check'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _description = 'Pre-work Check'
    _order = 'date desc, shift_id, employee_id, id'
    _check_company_auto = True

    _employee_shift_uniq = models.Constraint(
        'unique(employee_id, date, shift_id)',
        "A worker has only one pre-work check per shift and day.")

    name = fields.Char(copy=False, readonly=True, default='New')
    employee_id = fields.Many2one(
        'hr.employee', string='Worker', required=True, index=True, check_company=True, tracking=True,
        default=lambda self: self.env.user.employee_id)
    user_id = fields.Many2one(related='employee_id.user_id', string='Worker user')
    department_id = fields.Many2one(related='employee_id.department_id', store=True, index='btree_not_null')
    supervisor_id = fields.Many2one(
        related='employee_id.parent_id', string='Supervisor', store=True, index='btree_not_null')
    plant_id = fields.Many2one(
        'stock.warehouse', string='Plant', required=True, index=True, check_company=True,
        default=lambda self: _default_plant(self))
    date = fields.Date(required=True, index=True, default=fields.Date.context_today)
    shift_id = fields.Many2one('fp.work.shift', string='Shift', required=True, index=True,
                               default=lambda self: self.env['fp.work.shift']._fp_current()[0])
    checklist_id = fields.Many2one(
        'fp.prework.checklist', string='Checklist', compute='_compute_checklist_id', store=True,
        readonly=False, check_company=True)
    line_ids = fields.One2many('fp.prework.check.line', 'check_id', string='Items')
    state = fields.Selection(
        [('draft', 'To Do'), ('missed', 'Missed'), ('cleared', 'Cleared'), ('not_cleared', 'Not Cleared')],
        default='draft', required=True, readonly=True, copy=False, tracking=True, index=True)
    submitted_on = fields.Datetime(readonly=True, copy=False)
    submitted_by = fields.Many2one('res.users', readonly=True, copy=False)
    late = fields.Boolean(readonly=True, copy=False,
                          help="Completed after the shift started and the grace period had passed.")
    failed_items = fields.Char(compute='_compute_failed_items', store=True)
    verification = fields.Selection(
        [('confirmed', 'Confirmed'), ('false_declaration', 'False declaration')],
        readonly=True, copy=False, tracking=True,
        help="Result of the inspection that checked this worker.")
    verified_by = fields.Many2one('res.users', readonly=True, copy=False)
    verified_on = fields.Datetime(readonly=True, copy=False)
    action_ids = fields.One2many('fp.prework.action', 'check_id', string='Actions')
    note = fields.Text()
    company_id = fields.Many2one('res.company', required=True, index=True, default=lambda self: self.env.company)

    @api.depends('employee_id', 'plant_id')
    def _compute_checklist_id(self):
        for check in self:
            if check.employee_id and (not check.checklist_id or check.state in ('draft', 'missed')):
                check.checklist_id = self.env['fp.prework.checklist']._fp_for(check.employee_id, check.plant_id)

    @api.depends('line_ids.confirmed', 'line_ids.critical', 'state')
    def _compute_failed_items(self):
        for check in self:
            if check.state in ('cleared', 'not_cleared'):
                check.failed_items = ', '.join(check.line_ids.filtered(lambda l: not l.confirmed).mapped('name'))
            else:
                check.failed_items = False

    @api.onchange('checklist_id')
    def _onchange_checklist_id(self):
        if self.state in ('draft', 'missed'):
            self.line_ids = [Command.clear()] + self._fp_line_commands()

    def _fp_line_commands(self):
        return [Command.create({'item_id': item.id, 'name': item.name, 'critical': item.critical,
                                'sequence': item.sequence})
                for item in self.checklist_id.item_ids]

    @api.depends('employee_id', 'date', 'shift_id')
    def _compute_display_name(self):
        for check in self:
            check.display_name = '%s - %s %s' % (
                check.employee_id.name or '', check.date or '', check.shift_id.name or '')

    # ----- life cycle ----------------------------------------------------

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', 'New') in ('New', False):
                vals['name'] = self.env['ir.sequence'].next_by_code('fp.prework.check') or 'New'
        checks = super().create(vals_list)
        for check in checks.filtered(lambda c: c.checklist_id and not c.line_ids):
            check.with_context(fp_prework_internal=True).line_ids = check._fp_line_commands()
        return checks

    _LOCKED_FIELDS_OK = {'note', 'message_follower_ids', 'activity_ids'}

    def write(self, vals):
        if not self.env.context.get('fp_prework_internal') and set(vals) - self._LOCKED_FIELDS_OK:
            if self.filtered(lambda c: c.state in ('cleared', 'not_cleared')):
                raise UserError(self.env._(
                    "A submitted pre-work check is a record and cannot be changed. Add a note instead."))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_submitted(self):
        if self.filtered(lambda c: c.state in ('cleared', 'not_cleared')):
            raise UserError(self.env._("A submitted pre-work check cannot be deleted."))

    # ----- actions -------------------------------------------------------

    def _fp_grace_minutes(self):
        return int(self.env['ir.config_parameter'].sudo().get_param('fp_safety.prework_grace_minutes') or 30)

    def _fp_tz(self):
        return pytz.timezone(self.env.user.tz or self.employee_id.tz or 'UTC')

    def action_submit(self):
        for check in self:
            if check.state not in ('draft', 'missed'):
                continue
            if not check.line_ids:
                raise UserError(self.env._(
                    "%(check)s has no checklist items. Choose a checklist first.", check=check.display_name))
            failed = check.line_ids.filtered(lambda l: l.critical and not l.confirmed)
            now = fields.Datetime.now()
            deadline = check.shift_id._fp_start_datetime(check.date, check._fp_tz()) \
                + timedelta(minutes=check._fp_grace_minutes())
            check.with_context(fp_prework_internal=True).write({
                'state': 'not_cleared' if failed else 'cleared',
                'submitted_on': now,
                'submitted_by': self.env.user.id,
                'late': check.state == 'missed' or now > deadline,
            })
            check.activity_unlink(['mail.mail_activity_data_todo'])
            if failed:
                check._fp_alert_supervisor(
                    self.env._("Not cleared for work"),
                    self.env._("%(worker)s is not cleared for work: %(items)s.",
                               worker=check.employee_id.name, items=', '.join(failed.mapped('name'))),
                    'prework_not_cleared')
        return True

    def action_reset_draft(self):
        self.with_context(fp_prework_internal=True).write({
            'state': 'draft', 'submitted_on': False, 'submitted_by': False, 'late': False})
        return True

    def _fp_alert_supervisor(self, summary, note, alert_code):
        """To-do for the worker's supervisor; when the worker has no supervisor with a login,
        the alert goes to the roles set up for the event."""
        self.ensure_one()
        user = self.supervisor_id.user_id
        if user:
            self.sudo().activity_schedule('mail.mail_activity_data_todo', summary=summary, note=note,
                                          user_id=user.id)
        else:
            self.env['fp.alert'].notify(alert_code, self, plant=self.plant_id, subject=summary, body=note)

    @api.model
    def action_open_mine(self):
        """Open the current user's check for the shift running now, creating it if needed."""
        employee = self.env.user.employee_id
        if not employee:
            raise UserError(self.env._("Your user is not linked to an employee. Ask HR to link it."))
        shift, day = self.env['fp.work.shift']._fp_current()
        if not shift:
            raise UserError(self.env._("No shift is running now. Set up the shifts in Configuration."))
        check = self.search([('employee_id', '=', employee.id), ('date', '=', day), ('shift_id', '=', shift.id)],
                            limit=1)
        if not check:
            check = self.create({'employee_id': employee.id, 'date': day, 'shift_id': shift.id,
                                 'plant_id': (employee.fp_plant_id or _default_plant(self)).id})
        return {
            'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': check.id,
            'view_mode': 'form', 'target': 'current', 'name': self.env._("My Pre-work Check"),
        }

    # ----- missed checks -------------------------------------------------

    @api.model
    def _cron_flag_missed(self, now=None):
        """Mark Missed every worker who must be cleared and has no check once the grace period
        after the shift start has passed. Runs every 15 minutes; each shift is handled once a day."""
        now = now or fields.Datetime.now()
        grace = timedelta(minutes=self._fp_grace_minutes())
        Employee = self.env['hr.employee'].sudo()
        created = self.browse()
        for company in self.env['res.company'].sudo().search([]):
            tz = pytz.timezone(company.partner_id.tz or self.env.user.tz or 'UTC')
            local_today = pytz.utc.localize(now).astimezone(tz).date()
            shifts = self.env['fp.work.shift'].sudo().search(
                ['|', ('company_id', '=', False), ('company_id', '=', company.id)])
            for shift in shifts:
                for day in (local_today - timedelta(days=1), local_today):
                    start = shift._fp_start_datetime(day, tz)
                    if not (start + grace <= now < start + timedelta(hours=12)):
                        continue
                    workers = Employee.search([
                        ('company_id', '=', company.id), ('fp_prework_required', '=', True),
                        ('fp_shift_id', '=', shift.id)])
                    done = self.sudo().search([
                        ('employee_id', 'in', workers.ids), ('date', '=', day), ('shift_id', '=', shift.id),
                    ]).employee_id
                    for worker in workers - done:
                        check = self.sudo().with_company(company).create({
                            'employee_id': worker.id, 'date': day, 'shift_id': shift.id,
                            'company_id': company.id,
                            'plant_id': (worker.fp_plant_id or self.env['stock.warehouse'].sudo().search(
                                [('company_id', '=', company.id)], limit=1)).id,
                        })
                        check.with_context(fp_prework_internal=True).state = 'missed'
                        check._fp_alert_supervisor(
                            self.env._("Pre-work check missed"),
                            self.env._("%(worker)s has not completed the pre-work check for %(shift)s on %(day)s.",
                                       worker=worker.name, shift=shift.name, day=day),
                            'prework_missed')
                        created |= check
        return created


class FpPreworkCheckLine(models.Model):
    _name = 'fp.prework.check.line'
    _description = 'Pre-work Check Item'
    _order = 'sequence, id'

    check_id = fields.Many2one('fp.prework.check', required=True, index=True, ondelete='cascade')
    item_id = fields.Many2one('fp.prework.checklist.item', string='Checklist item', ondelete='set null')
    sequence = fields.Integer(default=10)
    name = fields.Char(string='Item', required=True)
    description = fields.Char(related='item_id.description')
    critical = fields.Boolean()
    confirmed = fields.Boolean(string='Done', help="Tick when the item is done or true.")
    remark = fields.Char()
    company_id = fields.Many2one(related='check_id.company_id', store=True, index=True)

    def write(self, vals):
        if not self.env.context.get('fp_prework_internal') and set(vals) - {'remark'}:
            if self.check_id.filtered(lambda c: c.state in ('cleared', 'not_cleared')):
                raise UserError(self.env._("The items of a submitted pre-work check cannot be changed."))
        return super().write(vals)


class HrEmployee(models.Model):
    _inherit = 'hr.employee'

    fp_prework_required = fields.Boolean(
        string='Pre-work Check Required', groups='hr.group_hr_user,fp_base.group_fp_user',
        help="The worker must complete the pre-work checklist before every shift. "
             "Workers who have not done it are marked Missed.")
    fp_shift_id = fields.Many2one('fp.work.shift', string='Usual Shift', groups='hr.group_hr_user,fp_base.group_fp_user')
    fp_plant_id = fields.Many2one('stock.warehouse', string='Plant', groups='hr.group_hr_user,fp_base.group_fp_user')
    fp_production_area_id = fields.Many2one(
        'fp.production.area', string='Production Area', groups='hr.group_hr_user,fp_base.group_fp_user',
        domain="[('plant_id', '=', fp_plant_id)] if fp_plant_id else []",
        help="Where the worker usually works. Choosing an area fills its plant.")
    fp_production_line_id = fields.Many2one(
        'mrp.workcenter', string='Production Line', groups='hr.group_hr_user,fp_base.group_fp_user',
        domain="[('area_id', '=', fp_production_area_id)] if fp_production_area_id else "
               "([('plant_id', '=', fp_plant_id)] if fp_plant_id else [])",
        help="Choosing a line fills its area and plant.")
    fp_prework_check_ids = fields.One2many('fp.prework.check', 'employee_id', groups='fp_base.group_fp_user')
    fp_prework_action_ids = fields.One2many('fp.prework.action', 'employee_id', groups='fp_base.group_fp_user')
    fp_prework_check_count = fields.Integer(compute='_compute_fp_prework_counts', groups='fp_base.group_fp_user')
    fp_prework_action_count = fields.Integer(compute='_compute_fp_prework_counts', groups='fp_base.group_fp_user')

    @api.onchange('fp_plant_id')
    def _onchange_fp_plant_id(self):
        if self.fp_production_area_id and self.fp_production_area_id.plant_id != self.fp_plant_id:
            self.fp_production_area_id = False

    @api.onchange('fp_production_area_id')
    def _onchange_fp_production_area_id(self):
        if self.fp_production_area_id:
            self.fp_plant_id = self.fp_production_area_id.plant_id
        if self.fp_production_line_id and self.fp_production_line_id.area_id != self.fp_production_area_id:
            self.fp_production_line_id = False

    @api.onchange('fp_production_line_id')
    def _onchange_fp_production_line_id(self):
        if self.fp_production_line_id:
            self.fp_production_area_id = self.fp_production_line_id.area_id
            self.fp_plant_id = self.fp_production_line_id.plant_id

    @api.constrains('fp_plant_id', 'fp_production_area_id', 'fp_production_line_id')
    def _check_fp_workplace(self):
        for employee in self.sudo():
            area, line = employee.fp_production_area_id, employee.fp_production_line_id
            if area and employee.fp_plant_id and area.plant_id != employee.fp_plant_id:
                raise ValidationError(self.env._("Production area %(area)s is not in plant %(plant)s.",
                                                 area=area.display_name, plant=employee.fp_plant_id.display_name))
            if line and area and line.area_id != area:
                raise ValidationError(self.env._("Production line %(line)s is not in area %(area)s.",
                                                 line=line.display_name, area=area.display_name))

    def _compute_fp_prework_counts(self):
        checks = dict(self.env['fp.prework.check']._read_group(
            [('employee_id', 'in', self.ids)], ['employee_id'], ['__count']))
        actions = dict(self.env['fp.prework.action']._read_group(
            [('employee_id', 'in', self.ids), ('state', '!=', 'cancelled')], ['employee_id'], ['__count']))
        for employee in self:
            employee.fp_prework_check_count = checks.get(employee, 0)
            employee.fp_prework_action_count = actions.get(employee, 0)

    def action_fp_view_prework_checks(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('fp_safety.fp_prework_check_action')
        action.update(domain=[('employee_id', '=', self.id)], context={'default_employee_id': self.id})
        return action

    def action_fp_view_prework_actions(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('fp_safety.fp_prework_action_action')
        action.update(domain=[('employee_id', '=', self.id)], context={'default_employee_id': self.id})
        return action


class HrEmployeePublic(models.Model):
    """Workers without HR rights read employees through their public profile: the pre-work
    settings must be on it too."""
    _inherit = 'hr.employee.public'

    fp_prework_required = fields.Boolean(string='Pre-work Check Required', readonly=True)
    fp_shift_id = fields.Many2one('fp.work.shift', string='Usual Shift', readonly=True)
    fp_plant_id = fields.Many2one('stock.warehouse', string='Plant', readonly=True)
    fp_production_area_id = fields.Many2one('fp.production.area', string='Production Area', readonly=True)
    fp_production_line_id = fields.Many2one('mrp.workcenter', string='Production Line', readonly=True)
