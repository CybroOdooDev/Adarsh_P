# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
"""Plant inspections of the pre-work checklists, and the actions taken against workers.

An inspector can walk the plant at any time, check the workers present against their pre-work
checks, and record what was found. Completing the inspection verifies the checks it covered
(confirmed, or a false declaration). For a worker who did not follow the checklist the
inspector takes an action: a note, a warning (verbal, written, final), a suspension or
retraining, and can open an NCR for a serious case.
"""
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import UserError

from .fp_prework import _default_plant

WARNING_LEVELS = ['verbal', 'written', 'final', 'suspension']


class FpPreworkInspection(models.Model):
    _name = 'fp.prework.inspection'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'fp.production.place.mixin']
    _description = 'Pre-work Inspection'
    _order = 'date desc, id desc'
    _check_company_auto = True

    name = fields.Char(copy=False, readonly=True, default='New')
    date = fields.Datetime(required=True, default=fields.Datetime.now, index=True, tracking=True)
    check_date = fields.Date(
        string='Checks of', required=True, default=fields.Date.context_today,
        help="Day of the pre-work checks being inspected.")
    shift_id = fields.Many2one('fp.work.shift', string='Shift',
                               default=lambda self: self.env['fp.work.shift']._fp_current()[0])
    inspector_id = fields.Many2one('res.users', string='Inspector', required=True,
                                   default=lambda self: self.env.user, tracking=True)
    plant_id = fields.Many2one('stock.warehouse', string='Plant', required=True, check_company=True,
                               default=lambda self: _default_plant(self))
    area = fields.Char(string='Exact place', help="Room or spot inspected, for example the raw meat room.")
    department_id = fields.Many2one('hr.department', string='Department',
                                    help="Only load the checks of this department.")
    state = fields.Selection([('draft', 'In Progress'), ('done', 'Completed'), ('cancel', 'Cancelled')],
                             default='draft', required=True, readonly=True, copy=False, tracking=True)
    line_ids = fields.One2many('fp.prework.inspection.line', 'inspection_id', string='Workers checked')
    observed_count = fields.Integer(compute='_compute_counts', store=True)
    compliant_count = fields.Integer(compute='_compute_counts', store=True)
    issue_count = fields.Integer(string='Issues', compute='_compute_counts', store=True)
    compliance_rate = fields.Float(compute='_compute_counts', store=True, aggregator='avg')
    action_ids = fields.One2many('fp.prework.action', 'inspection_id', string='Actions')
    action_count = fields.Integer(compute='_compute_action_count')
    note = fields.Html(string='Observations')
    company_id = fields.Many2one('res.company', required=True, index=True, default=lambda self: self.env.company)

    @api.depends('line_ids.finding')
    def _compute_counts(self):
        for inspection in self:
            lines = inspection.line_ids
            compliant = len(lines.filtered(lambda l: l.finding == 'compliant'))
            inspection.observed_count = len(lines)
            inspection.compliant_count = compliant
            inspection.issue_count = len(lines) - compliant
            inspection.compliance_rate = 100.0 * compliant / len(lines) if lines else 0.0

    @api.depends('action_ids')
    def _compute_action_count(self):
        for inspection in self:
            inspection.action_count = len(inspection.action_ids)

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', 'New') in ('New', False):
                vals['name'] = self.env['ir.sequence'].next_by_code('fp.prework.inspection') or 'New'
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.context.get('fp_prework_internal') and set(vals) - {'note', 'message_follower_ids'}:
            if self.filtered(lambda i: i.state == 'done'):
                raise UserError(self.env._("A completed inspection cannot be changed. Add an observation instead."))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_done(self):
        if self.filtered(lambda i: i.state == 'done'):
            raise UserError(self.env._("A completed inspection cannot be deleted."))

    def action_load_checks(self):
        """Add a line for every pre-work check of the day, shift and plant not listed yet. With a
        production line (or area) set, only the workers placed on it are loaded."""
        for inspection in self.filtered(lambda i: i.state == 'draft'):
            domain = [('date', '=', inspection.check_date), ('plant_id', '=', inspection.plant_id.id)]
            if inspection.shift_id:
                domain.append(('shift_id', '=', inspection.shift_id.id))
            if inspection.department_id:
                domain.append(('department_id', '=', inspection.department_id.id))
            # workers placed on the line (or area); inspectors may have no HR rights to search them
            place = [('fp_production_line_id', '=', inspection.production_line_id.id)] \
                if inspection.production_line_id else \
                [('fp_production_area_id', '=', inspection.production_area_id.id)] \
                if inspection.production_area_id else None
            if place:
                domain.append(('employee_id', 'in', self.env['hr.employee'].sudo().search(place).ids))
            checks = self.env['fp.prework.check'].search(domain)
            listed = inspection.line_ids.employee_id
            inspection.line_ids = [
                fields.Command.create({'employee_id': check.employee_id.id, 'check_id': check.id,
                                       'finding': check._fp_default_finding()})
                for check in checks if check.employee_id not in listed]
        return True

    def action_complete(self):
        for inspection in self.filtered(lambda i: i.state == 'draft'):
            if not inspection.line_ids:
                raise UserError(self.env._("Add the workers you checked before completing the inspection."))
            now = fields.Datetime.now()
            for line in inspection.line_ids.filtered('check_id'):
                line.check_id.with_context(fp_prework_internal=True).write({
                    'verification': 'confirmed' if line.finding == 'compliant' else 'false_declaration'
                    if line.finding in ('false_declaration', 'not_followed') else line.check_id.verification,
                    'verified_by': self.env.user.id,
                    'verified_on': now,
                })
            inspection.with_context(fp_prework_internal=True).state = 'done'
            issues = inspection.line_ids.filtered(lambda l: l.finding != 'compliant' and not l.action_id)
            if issues:
                inspection.message_post(body=self.env._(
                    "%(count)s worker(s) with an issue have no action yet: %(names)s.",
                    count=len(issues), names=', '.join(issues.employee_id.mapped('name'))))
        return True

    def action_cancel(self):
        self.filtered(lambda i: i.state == 'draft').with_context(fp_prework_internal=True).state = 'cancel'
        return True

    def action_reset_draft(self):
        self.filtered(lambda i: i.state == 'cancel').with_context(fp_prework_internal=True).state = 'draft'
        return True

    def action_view_actions(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('fp_safety.fp_prework_action_action')
        action.update(domain=[('inspection_id', '=', self.id)], context={'default_inspection_id': self.id})
        return action

    def action_print(self):
        return self.env.ref('fp_safety.action_report_fp_prework_inspection').report_action(self)


class FpPreworkInspectionLine(models.Model):
    _name = 'fp.prework.inspection.line'
    _description = 'Pre-work Inspection Line'
    _order = 'id'

    inspection_id = fields.Many2one('fp.prework.inspection', required=True, index=True, ondelete='cascade')
    employee_id = fields.Many2one('hr.employee', string='Worker', required=True)
    department_id = fields.Many2one(related='employee_id.department_id')
    check_id = fields.Many2one(
        'fp.prework.check', string='Pre-work check', compute='_compute_check_id', store=True, readonly=False,
        domain="[('employee_id', '=', employee_id)]")
    check_state = fields.Selection(related='check_id.state', string='Check status')
    finding = fields.Selection(
        [('compliant', 'Compliant'),
         ('not_submitted', 'Checklist not done'),
         ('not_followed', 'Checklist not followed'),
         ('false_declaration', 'False declaration')],
        required=True, default='compliant',
        help="Compliant: checklist done and followed. Checklist not done: no check, or Missed. "
             "Checklist not followed: an item was not respected at work (for example jewellery worn). "
             "False declaration: the worker ticked an item that was not true.")
    item_id = fields.Many2one(
        'fp.prework.checklist.item', string='Item not followed',
        domain="[('checklist_id', '=', checklist_id)]")
    checklist_id = fields.Many2one(related='check_id.checklist_id')
    note = fields.Char()
    action_id = fields.Many2one('fp.prework.action', string='Action', readonly=True, copy=False)
    state = fields.Selection(related='inspection_id.state')
    company_id = fields.Many2one(related='inspection_id.company_id', store=True, index=True)

    @api.depends('employee_id', 'inspection_id.check_date', 'inspection_id.shift_id')
    def _compute_check_id(self):
        for line in self:
            if not line.employee_id:
                line.check_id = False
                continue
            domain = [('employee_id', '=', line.employee_id.id), ('date', '=', line.inspection_id.check_date)]
            if line.inspection_id.shift_id:
                domain.append(('shift_id', '=', line.inspection_id.shift_id.id))
            line.check_id = self.env['fp.prework.check'].search(domain, limit=1)

    @api.onchange('check_id')
    def _onchange_check_id(self):
        if self.employee_id:
            self.finding = self.check_id._fp_default_finding() if self.check_id else 'not_submitted'

    def action_take_action(self):
        """Open a new action for this worker, with the level suggested from their history."""
        self.ensure_one()
        if self.action_id:
            return {'type': 'ir.actions.act_window', 'res_model': 'fp.prework.action',
                    'res_id': self.action_id.id, 'view_mode': 'form', 'target': 'current'}
        reason = dict(self._fields['finding'].selection).get(self.finding)
        if self.item_id:
            reason = '%s: %s' % (reason, self.item_id.name)
        if self.note:
            reason = '%s. %s' % (reason, self.note)
        return {
            'type': 'ir.actions.act_window', 'res_model': 'fp.prework.action', 'view_mode': 'form',
            'target': 'current', 'name': self.env._("Take Action"),
            'context': {
                'default_employee_id': self.employee_id.id,
                'default_inspection_id': self.inspection_id.id,
                'default_inspection_line_id': self.id,
                'default_check_id': self.check_id.id,
                'default_reason': reason,
                'default_plant_id': self.inspection_id.plant_id.id,
            },
        }


class FpPreworkCheckFinding(models.Model):
    _inherit = 'fp.prework.check'

    def _fp_default_finding(self):
        self.ensure_one()
        return 'compliant' if self.state == 'cleared' else 'not_submitted' \
            if self.state in ('draft', 'missed') else 'not_followed'


class FpPreworkAction(models.Model):
    _name = 'fp.prework.action'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _description = 'Employee Action'
    _order = 'date desc, id desc'
    _check_company_auto = True

    name = fields.Char(copy=False, readonly=True, default='New')
    employee_id = fields.Many2one('hr.employee', string='Worker', required=True, index=True, tracking=True,
                                  check_company=True)
    department_id = fields.Many2one(related='employee_id.department_id', store=True)
    supervisor_id = fields.Many2one(related='employee_id.parent_id', string='Supervisor', store=True)
    date = fields.Date(required=True, default=fields.Date.context_today, index=True)
    plant_id = fields.Many2one('stock.warehouse', string='Plant', check_company=True,
                               default=lambda self: _default_plant(self))
    action_type = fields.Selection(
        [('note', 'Note only'), ('verbal', 'Verbal warning'), ('written', 'Written warning'),
         ('final', 'Final warning'), ('suspension', 'Suspension'), ('retraining', 'Retraining')],
        string='Action', required=True, tracking=True,
        default=lambda self: self._default_action_type())
    suggested_type = fields.Selection(
        [('verbal', 'Verbal warning'), ('written', 'Written warning'),
         ('final', 'Final warning'), ('suspension', 'Suspension')],
        string='Suggested level', compute='_compute_suggested_type',
        help="Next warning level from the worker's warnings in the look-back period (Settings).")
    previous_warning_count = fields.Integer(compute='_compute_suggested_type')
    reason = fields.Text(required=True)
    inspection_id = fields.Many2one('fp.prework.inspection', string='Inspection', index='btree_not_null',
                                    ondelete='set null')
    inspection_line_id = fields.Many2one('fp.prework.inspection.line', ondelete='set null')
    check_id = fields.Many2one('fp.prework.check', string='Pre-work check', ondelete='set null')
    training_topic = fields.Char(help="What the worker must be retrained on.")
    due_date = fields.Date(string='Retraining due')
    completed_on = fields.Date(readonly=True, copy=False)
    suspension_from = fields.Date()
    suspension_to = fields.Date()
    issued_by = fields.Many2one('res.users', readonly=True, copy=False)
    issued_on = fields.Datetime(readonly=True, copy=False)
    ncr_id = fields.Many2one('fp.ncr', string='NCR', readonly=True, copy=False, ondelete='set null')
    state = fields.Selection(
        [('draft', 'Draft'), ('issued', 'Issued'), ('done', 'Completed'), ('cancelled', 'Cancelled')],
        default='draft', required=True, readonly=True, copy=False, tracking=True, index=True)
    company_id = fields.Many2one('res.company', required=True, index=True, default=lambda self: self.env.company)

    @api.model
    def _default_action_type(self):
        employee = self.env['hr.employee'].browse(self.env.context.get('default_employee_id'))
        return self._fp_next_level(employee) if employee else 'verbal'

    @api.model
    def _fp_lookback_days(self):
        return int(self.env['ir.config_parameter'].sudo().get_param('fp_safety.prework_warning_days') or 365)

    @api.model
    def _fp_warning_history(self, employee, before=None, exclude=None):
        since = fields.Date.context_today(self) - timedelta(days=self._fp_lookback_days())
        domain = [('employee_id', '=', employee.id), ('state', 'in', ('issued', 'done')),
                  ('action_type', 'in', WARNING_LEVELS), ('date', '>=', since)]
        if exclude:
            domain.append(('id', 'not in', exclude.ids))
        return self.search(domain)

    @api.model
    def _fp_next_level(self, employee, exclude=None):
        history = self._fp_warning_history(employee, exclude=exclude)
        if not history:
            return 'verbal'
        highest = max(WARNING_LEVELS.index(level) for level in history.mapped('action_type'))
        return WARNING_LEVELS[min(highest + 1, len(WARNING_LEVELS) - 1)]

    @api.depends('employee_id')
    def _compute_suggested_type(self):
        for action in self:
            if action.employee_id:
                exclude = action if isinstance(action.id, int) else self.browse()
                action.suggested_type = self._fp_next_level(action.employee_id, exclude=exclude)
                action.previous_warning_count = len(self._fp_warning_history(action.employee_id, exclude=exclude))
            else:
                action.suggested_type = False
                action.previous_warning_count = 0

    @api.onchange('employee_id')
    def _onchange_employee_id(self):
        if self.employee_id and self.state == 'draft' and self.action_type in WARNING_LEVELS:
            self.action_type = self._fp_next_level(self.employee_id)

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', 'New') in ('New', False):
                vals['name'] = self.env['ir.sequence'].next_by_code('fp.prework.action') or 'New'
        actions = super().create(vals_list)
        for action in actions.filtered('inspection_line_id'):
            action.inspection_line_id.action_id = action
        return actions

    def write(self, vals):
        if not self.env.context.get('fp_prework_internal') and set(vals) - {
                'reason', 'message_follower_ids', 'activity_ids'}:
            if self.filtered(lambda a: a.state in ('issued', 'done') and a.action_type != 'retraining'
                             or a.state == 'done'):
                raise UserError(self.env._("An issued action cannot be changed. Cancel it and issue a new one."))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_issued(self):
        if self.filtered(lambda a: a.state in ('issued', 'done')):
            raise UserError(self.env._("An issued action cannot be deleted. Cancel it instead."))

    def action_issue(self):
        for action in self.filtered(lambda a: a.state == 'draft'):
            if action.action_type == 'retraining' and not action.due_date:
                raise UserError(self.env._("Set the date the retraining is due."))
            if action.action_type == 'suspension' and not (action.suspension_from and action.suspension_to):
                raise UserError(self.env._("Set the suspension dates."))
            vals = {'state': 'issued', 'issued_by': self.env.user.id, 'issued_on': fields.Datetime.now()}
            if action.action_type == 'note':
                vals['state'] = 'done'
            action.with_context(fp_prework_internal=True).write(vals)
            responsible = action.supervisor_id.user_id or action.employee_id.user_id
            if action.action_type == 'retraining' and responsible:
                action.sudo().activity_schedule(
                    'mail.mail_activity_data_todo', date_deadline=action.due_date, user_id=responsible.id,
                    summary=self.env._("Retraining due"),
                    note=self.env._("%(worker)s: %(topic)s", worker=action.employee_id.name,
                                    topic=action.training_topic or action.reason))
            elif responsible and action.action_type != 'note':
                action.message_notify(
                    partner_ids=responsible.partner_id.ids,
                    subject=dict(self._fields['action_type'].selection)[action.action_type],
                    body=self.env._("%(type)s issued to %(worker)s: %(reason)s",
                                    type=dict(self._fields['action_type'].selection)[action.action_type],
                                    worker=action.employee_id.name, reason=action.reason))
        return True

    def action_mark_completed(self):
        for action in self.filtered(lambda a: a.state == 'issued' and a.action_type == 'retraining'):
            action.with_context(fp_prework_internal=True).write(
                {'state': 'done', 'completed_on': fields.Date.context_today(self)})
            action.activity_unlink(['mail.mail_activity_data_todo'])
        return True

    def action_cancel(self):
        self.filtered(lambda a: a.state != 'cancelled').with_context(fp_prework_internal=True).write(
            {'state': 'cancelled'})
        self.activity_unlink(['mail.mail_activity_data_todo'])
        return True

    def action_reset_draft(self):
        self.filtered(lambda a: a.state == 'cancelled').with_context(fp_prework_internal=True).write(
            {'state': 'draft', 'issued_by': False, 'issued_on': False})
        return True

    def action_open_ncr(self):
        self.ensure_one()
        if not self.ncr_id:
            ncr = self.env['fp.ncr'].sudo().create({
                'description': self.env._("Pre-work checklist not followed by %(worker)s: %(reason)s",
                                          worker=self.employee_id.name, reason=self.reason),
                'source': 'fp_safety', 'severity': 'major',
                'source_model': self._name, 'source_res_id': self.id,
                'plant_id': self.plant_id.id, 'company_id': self.company_id.id,
            })
            ncr._fp_open_capa(self.env._(
                "Find why the pre-work checklist was not followed, correct it and record what was done."))
            self.with_context(fp_prework_internal=True).ncr_id = ncr
        return {'type': 'ir.actions.act_window', 'res_model': 'fp.ncr', 'res_id': self.ncr_id.id,
                'view_mode': 'form', 'target': 'current'}

    def action_print(self):
        return self.env.ref('fp_safety.action_report_fp_prework_action').report_action(self)
