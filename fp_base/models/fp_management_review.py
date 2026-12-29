# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from datetime import datetime, time, timedelta, timezone

from dateutil.relativedelta import relativedelta

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError


class FpManagementReview(models.Model):
    """Periodic review of the food safety and quality system by top management: the figures of the period,
    what was concluded from them, and the actions decided."""

    _name = 'fp.management.review'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'fp.audit.mixin']
    _description = 'Management Review'
    _order = 'meeting_date desc, id desc'
    _check_company_auto = True
    _fp_audit_fields = ('date_from', 'date_to', 'meeting_date', 'chairperson_id', 'conclusion')
    _fp_audit_state_field = 'state'

    name = fields.Char(string='Reference', required=True, copy=False, readonly=True, default='New')
    state = fields.Selection(
        [('planned', 'Planned'), ('in_progress', 'In progress'), ('closed', 'Closed'), ('cancelled', 'Cancelled')],
        string='Status', default='planned', required=True, readonly=True, copy=False, tracking=True, index=True)
    meeting_date = fields.Date(required=True, tracking=True, index=True, default=fields.Date.context_today)
    date_from = fields.Date(
        string='Period from', required=True,
        default=lambda self: fields.Date.context_today(self) + relativedelta(day=1))
    date_to = fields.Date(
        string='Period to', required=True,
        default=lambda self: fields.Date.context_today(self) + relativedelta(day=31))
    plant_id = fields.Many2one(
        'stock.warehouse', string='Plant', index='btree_not_null', check_company=True,
        help="Leave empty to review the whole company.")
    chairperson_id = fields.Many2one(
        'res.users', string='Chairperson', required=True, tracking=True, default=lambda self: self.env.user)
    # the public employees: a food manager has no access to the private data of hr.employee
    attendee_ids = fields.Many2many(
        'hr.employee.public', string='Attendees', check_company=True,
        domain="['|', ('user_id', '=', False), ('user_id', '!=', chairperson_id)]",
        help="Employees who took part, besides the chairperson.")
    company_id = fields.Many2one('res.company', required=True, index=True, default=lambda self: self.env.company)

    input_ids = fields.One2many('fp.management.review.input', 'review_id', string='Figures')
    previous_action_ids = fields.Many2many(
        'fp.management.review.action', 'fp_management_review_previous_action_rel', 'review_id', 'action_id',
        string='Pending Actions', readonly=True, copy=False,
        help="Actions of earlier reviews that were not done yet when the figures were taken.")
    conclusion = fields.Text(
        string='Conclusion and Decisions', copy=False,
        help="What was discussed and decided, with changes, resources and ideas for improvement. Required to close the "
             "review.")
    action_ids = fields.One2many('fp.management.review.action', 'review_id', string='Actions')
    open_action_count = fields.Integer(compute='_compute_open_action_count')
    capa_count = fields.Integer(compute='_compute_capa_count')
    next_review_date = fields.Date(
        string='Next review', copy=False, help="The chairperson gets a to-do for this date when the review is closed.")
    closed_date = fields.Date(string='Closed on', readonly=True, copy=False)
    closed_by_id = fields.Many2one('res.users', string='Closed by', readonly=True, copy=False)

    @api.onchange('chairperson_id')
    def _onchange_chairperson_id(self):
        """The chairperson is there anyway, so is not listed as an attendee too."""
        self.attendee_ids = self.attendee_ids.filtered(
            lambda employee: not employee.user_id or employee.user_id != self.chairperson_id)

    @api.depends('action_ids.state')
    def _compute_open_action_count(self):
        for review in self:
            review.open_action_count = len(review.action_ids.filtered(lambda action: action.state == 'open'))

    @api.depends('action_ids.capa_id')
    def _compute_capa_count(self):
        for review in self:
            review.capa_count = len(review.sudo().action_ids.capa_id)

    @api.constrains('date_from', 'date_to')
    def _check_period(self):
        for review in self:
            if review.date_from > review.date_to:
                raise ValidationError(self.env._("The period of the review ends before it starts."))

    @api.constrains('meeting_date', 'next_review_date')
    def _check_next_review_date(self):
        for review in self:
            if review.next_review_date and review.next_review_date <= review.meeting_date:
                raise ValidationError(self.env._("The next review must be after the meeting date."))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', 'New') == 'New':
                vals['name'] = self.env['ir.sequence'].next_by_code('fp.management.review') or 'New'
        return super().create(vals_list)

    def write(self, vals):
        locked = {'meeting_date', 'date_from', 'date_to', 'plant_id', 'chairperson_id', 'attendee_ids', 'company_id',
                  'conclusion', 'next_review_date', 'previous_action_ids'}
        if locked & set(vals) and any(review.state in ('closed', 'cancelled') for review in self):
            raise UserError(self.env._("A closed or cancelled management review cannot be changed."))
        # the figures belong to the period and plant they were taken for
        if {'date_from', 'date_to', 'plant_id', 'company_id'} & set(vals) \
                and any(review.state != 'planned' for review in self):
            raise UserError(self.env._("The period and plant cannot be changed once the review has started."))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_started(self):
        if any(review.state not in ('planned', 'cancelled') for review in self):
            raise UserError(self.env._("Only a planned or cancelled management review can be deleted."))

    def _fp_check_open(self):
        if any(review.state in ('closed', 'cancelled') for review in self):
            raise UserError(self.env._("The figures and actions of a closed or cancelled review cannot be changed."))

    # ------------------------------------------------------------------
    # Figures
    # ------------------------------------------------------------------
    def _fp_input_definitions(self):
        """Figures shown to management, one per kind of record. Other modules extend this list with their own.

        code: identifies the figure when the figures are refreshed
        name: label
        model: model whose records are counted
        date_field: the records dated in the period count
        state_field: field that tells whether a record is closed, ``state`` by default
        closed: values of that field that mean closed; every other value is not closed
        domain: which records count at all, for example without the cancelled ones
        plant_field: path to the plant; without it, a plant review shows the figure of the whole company
        """
        _ = self.env._
        return [
            {'code': 'audit', 'name': _("Audits"), 'model': 'fp.audit', 'date_field': 'planned_date',
             'closed': ('closed',), 'domain': [('state', '!=', 'cancelled')], 'plant_field': 'plant_id'},
            {'code': 'finding', 'name': _("Audit findings"), 'model': 'fp.audit.finding', 'date_field': 'create_date',
             'closed': ('closed',), 'domain': [('audit_id.state', '!=', 'cancelled')], 'plant_field': 'plant_id'},
            {'code': 'ncr', 'name': _("NCRs"), 'model': 'fp.ncr', 'date_field': 'create_date',
             'closed': ('closed',), 'domain': [], 'plant_field': 'plant_id'},
            {'code': 'capa', 'name': _("CAPAs"), 'model': 'fp.capa', 'date_field': 'create_date',
             'closed': ('closed',), 'domain': [('state', '!=', 'cancel')]},
            {'code': 'complaint', 'name': _("Customer complaints"), 'model': 'fp.complaint',
             'date_field': 'received_date', 'closed': ('closed',), 'domain': [], 'plant_field': 'plant_id'},
            {'code': 'oos', 'name': _("OOS investigations"), 'model': 'fp.quality.oos', 'date_field': 'create_date',
             'closed': ('closed',), 'domain': [('state', '!=', 'cancel')]},
            {'code': 'calibration', 'name': _("Calibrations (closed = passed)"), 'model': 'fp.calibration',
             'date_field': 'calibration_date', 'state_field': 'result', 'closed': ('pass',), 'domain': [],
             'plant_field': 'plant_id'},
            {'code': 'compliance', 'name': _("Licences and certificates (closed = renewed)"),
             'model': 'fp.compliance.item', 'date_field': 'expiry_date', 'closed': ('renewed',),
             'domain': [('state', '!=', 'cancelled')], 'plant_field': 'plant_id'},
        ]

    def _fp_input_domain(self, definition):
        """Every record of a figure: those of the company and plant, dated in the period of this review."""
        self.ensure_one()
        date_field, start, end = definition['date_field'], self.date_from, self.date_to + timedelta(days=1)
        if self.env[definition['model']]._fields[date_field].type == 'datetime':
            start, end = (  # the days of the user, not those of UTC
                self.env.tz.localize(datetime.combine(day, time.min)).astimezone(timezone.utc).replace(tzinfo=None)
                for day in (start, end))
        domain = [*definition['domain'], (date_field, '>=', start), (date_field, '<', end),
                  ('company_id', 'in', [self.company_id.id, False])]
        if self.plant_id and definition.get('plant_field'):
            domain.append((definition['plant_field'], '=', self.plant_id.id))
        return domain

    def _fp_load_inputs(self):
        """Take the figures. They are counted as superuser, so that they do not depend on who takes them;
        the comments already entered are kept."""
        for review in self:
            existing = {line.code: line for line in review.input_ids}
            codes = set()
            for sequence, definition in enumerate(review._fp_input_definitions(), start=1):
                code = definition['code']
                codes.add(code)
                records = self.env[definition['model']].sudo()
                name = definition['name']
                if review.plant_id and not definition.get('plant_field'):
                    name = self.env._("%s (whole company)", name)
                domain = review._fp_input_domain(definition)
                total = records.search_count(domain)
                closed = records.search_count(
                    [*domain, (definition.get('state_field', 'state'), 'in', definition['closed'])])
                values = {
                    'sequence': sequence, 'name': name,
                    'closed_count': closed, 'open_count': total - closed, 'count': total,
                }
                if code in existing:
                    existing[code].write(values)
                else:
                    self.env['fp.management.review.input'].create({'review_id': review.id, 'code': code, **values})
            review.input_ids.filtered(lambda line: line.code not in codes).unlink()
            review.previous_action_ids = self.env['fp.management.review.action'].search([
                ('review_id.state', '=', 'closed'), ('review_id', '!=', review.id), ('state', '=', 'open'),
                ('company_id', '=', review.company_id.id), ('plant_id', '=', review.plant_id.id)])

    # ------------------------------------------------------------------
    # Workflow
    # ------------------------------------------------------------------
    def action_start(self):
        if any(review.state != 'planned' for review in self):
            raise UserError(self.env._("Only a planned management review can be started."))
        self._fp_load_inputs()
        self.write({'state': 'in_progress'})
        return True

    def action_refresh_inputs(self):
        if any(review.state != 'in_progress' for review in self):
            raise UserError(self.env._("Figures are taken while the management review is in progress."))
        self._fp_load_inputs()
        return True

    def action_close(self):
        """Close the review (QA Manager): its figures and decisions are fixed, and each owner gets a to-do."""
        if not (self.env.su or self.env.user.has_group('fp_base.group_fp_qa_manager')):
            raise UserError(self.env._("Only a QA Manager can close a management review."))
        for review in self:
            if review.state != 'in_progress':
                raise UserError(self.env._("Only a management review in progress can be closed."))
            if not (review.conclusion or '').strip():
                raise UserError(self.env._("Enter the conclusion and decisions before closing the review."))
            review.write({
                'state': 'closed', 'closed_by_id': self.env.user.id, 'closed_date': fields.Date.context_today(review)})
            review.action_ids._fp_schedule_todo()
            if review.next_review_date:
                review.activity_schedule(
                    'mail.mail_activity_data_todo', review.next_review_date, user_id=review.chairperson_id.id,
                    summary=self.env._("Hold the next management review"))
        return True

    def action_cancel(self):
        if any(review.state not in ('planned', 'in_progress') for review in self):
            raise UserError(self.env._("A closed management review cannot be cancelled."))
        self.write({'state': 'cancelled'})
        return True

    def action_view_capa(self):
        """Open the CAPAs created from the actions of this review."""
        self.ensure_one()
        action = self.env['ir.actions.actions']._for_xml_id('fp_base.action_fp_capa')
        action.update(domain=[('id', 'in', self.sudo().action_ids.capa_id.ids)], context={'create': False})
        return action


class FpManagementReviewInput(models.Model):
    _name = 'fp.management.review.input'
    _description = 'Management Review Figure'
    _order = 'sequence, id'

    review_id = fields.Many2one('fp.management.review', required=True, index=True, ondelete='cascade')
    review_state = fields.Selection(related='review_id.state', string='Review status')
    sequence = fields.Integer(readonly=True)
    code = fields.Char(required=True, readonly=True)
    name = fields.Char(string='Figure', required=True, readonly=True)
    closed_count = fields.Integer(string='Closed', readonly=True)
    open_count = fields.Integer(string='Not closed', readonly=True)
    count = fields.Integer(string='Total', readonly=True)
    comment = fields.Char()

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        lines.review_id._fp_check_open()
        return lines

    def write(self, vals):
        self.review_id._fp_check_open()
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_closed(self):
        self.review_id.filtered(lambda review: review.state != 'cancelled')._fp_check_open()

    def action_view_records(self):
        """Open every record of the figure, grouped by status."""
        self.ensure_one()
        definition = next(
            (item for item in self.review_id._fp_input_definitions() if item['code'] == self.code), None)
        if not definition:
            raise UserError(self.env._("This figure is no longer available."))
        return {
            'type': 'ir.actions.act_window', 'name': self.name, 'res_model': definition['model'],
            'view_mode': 'list,form', 'domain': self.review_id._fp_input_domain(definition),
            'context': {'create': False, 'group_by': definition.get('state_field', 'state')},
        }


class FpManagementReviewAction(models.Model):
    _name = 'fp.management.review.action'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'fp.audit.mixin']
    _description = 'Management Review Action'
    _order = 'due_date, id'
    _fp_audit_fields = ('responsible_id', 'due_date', 'result')
    _fp_audit_state_field = 'state'

    review_id = fields.Many2one('fp.management.review', required=True, index=True, ondelete='cascade')
    review_state = fields.Selection(related='review_id.state', string='Review status')
    company_id = fields.Many2one(related='review_id.company_id', store=True, index=True)
    plant_id = fields.Many2one(related='review_id.plant_id', store=True, index='btree_not_null')
    name = fields.Char(string='Action', required=True)
    responsible_id = fields.Many2one(
        'res.users', string='Responsible', required=True, tracking=True, index=True,
        domain=lambda self: [('all_group_ids', 'in', self.env.ref('fp_base.group_fp_user').ids)])
    due_date = fields.Date(required=True, tracking=True)
    state = fields.Selection(
        [('open', 'Open'), ('done', 'Done')], string='Status', default='open', required=True, readonly=True,
        copy=False, tracking=True, index=True)
    result = fields.Text(copy=False, help="What was done. Required to mark the action as done.")
    done_date = fields.Date(string='Done on', readonly=True, copy=False)
    capa_id = fields.Many2one(
        'fp.capa', string='CAPA', readonly=True, copy=False, index='btree_not_null', ondelete='set null')
    is_overdue = fields.Boolean(compute='_compute_is_overdue', search='_search_is_overdue')

    @api.depends('due_date', 'state', 'review_id.state')
    def _compute_is_overdue(self):
        today = fields.Date.context_today(self)
        for action in self:
            action.is_overdue = bool(
                action.state == 'open' and action.review_id.state != 'cancelled'
                and action.due_date and action.due_date < today)

    def _search_is_overdue(self, operator, value):
        if operator != 'in':
            return NotImplemented
        domain = ['&', '&', ('due_date', '<', fields.Date.context_today(self)), ('state', '=', 'open'),
                  ('review_id.state', '!=', 'cancelled')]
        return domain if True in value else ['!'] + domain

    @api.model_create_multi
    def create(self, vals_list):
        actions = super().create(vals_list)
        actions.review_id._fp_check_open()
        return actions

    def write(self, vals):
        decided = {'review_id', 'name', 'responsible_id', 'due_date', 'capa_id'} & set(vals)
        if decided and not (self.env.su or self.env.user.has_group('fp_base.group_fp_manager')):
            raise UserError(self.env._("Only a manager can change what was decided in the management review."))
        if {'review_id', 'name'} & decided:
            self.review_id._fp_check_open()
        result = super().write(vals)
        if {'responsible_id', 'due_date'} & decided:
            self.filtered(lambda action: action.review_id.state == 'closed')._fp_schedule_todo()
        return result

    @api.ondelete(at_uninstall=False)
    def _unlink_except_closed(self):
        self.review_id.filtered(lambda review: review.state != 'cancelled')._fp_check_open()

    def _fp_schedule_todo(self):
        """One to-do per open action, for its responsible person on its due date."""
        actions = self.filtered(lambda action: action.state == 'open')
        actions.activity_unlink(['mail.mail_activity_data_todo'])
        for action in actions:
            action.activity_schedule(
                'mail.mail_activity_data_todo', action.due_date, user_id=action.responsible_id.id, summary=action.name)

    def _fp_check_started(self):
        if any(action.review_id.state not in ('in_progress', 'closed') for action in self):
            raise UserError(self.env._("Start the management review first."))

    def action_done(self):
        self._fp_check_started()
        for action in self:
            if action.state != 'open':
                raise UserError(self.env._("Only an open action can be marked as done."))
            if not (action.result or '').strip():
                raise UserError(self.env._("Enter the result of the action first: %s", action.name))
            capa = action.sudo().capa_id
            if capa and capa.state not in ('closed', 'cancel'):
                raise UserError(self.env._("Close %s first.", capa.name))
            action.write({'state': 'done', 'done_date': fields.Date.context_today(action)})
            action.activity_feedback(['mail.mail_activity_data_todo'], feedback=action.result)
        return True

    def action_reopen(self):
        if not (self.env.su or self.env.user.has_group('fp_base.group_fp_manager')):
            raise UserError(self.env._("Only a manager can reopen an action."))
        self.write({'state': 'open', 'done_date': False})
        self.filtered(lambda action: action.review_id.state == 'closed')._fp_schedule_todo()
        return True

    def action_create_capa(self):
        """Follow the action up as a CAPA, and open it."""
        self.ensure_one()
        self._fp_check_started()
        if self.state != 'open' or self.capa_id:
            raise UserError(self.env._("A CAPA is created once, for an open action."))
        self.capa_id = self.env['fp.capa'].create({
            'title': self.name, 'source': 'management_review', 'responsible_id': self.responsible_id.id,
            'due_date': self.due_date, 'company_id': self.company_id.id,
            'description': self.env._("Decided in management review %(review)s: %(action)s",
                                      review=self.review_id.name, action=self.name),
        })
        return {
            'type': 'ir.actions.act_window', 'res_model': 'fp.capa', 'view_mode': 'form', 'res_id': self.capa_id.id}
