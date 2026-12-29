# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

VERIFIER_GROUPS = ('fp_safety.group_fp_food_safety', 'fp_base.group_fp_manager')
LOG_LOCKED_STATES = ('verified', 'failed')


class FpSanitationPlan(models.Model):
    """A cleaning or sanitation programme of one line or area: the checklist,
    how long a clean stays valid and the swab limit. A line is ready for
    production when its latest cleaning is verified and still valid."""

    _name = 'fp.sanitation.plan'
    _inherit = ['mail.thread', 'fp.audit.mixin']
    _description = 'Sanitation Plan'
    _order = 'plant_id, line_id, name, id'
    _check_company_auto = True
    _fp_audit_fields = ('name', 'plant_id', 'line_id', 'task_type', 'validity_hours', 'atp_required',
                        'atp_limit', 'gate_stage_start', 'active')

    name = fields.Char(required=True, translate=True)
    active = fields.Boolean(default=True)
    plant_id = fields.Many2one('stock.warehouse', string='Plant', required=True, index=True, check_company=True)
    line_id = fields.Many2one(
        'mrp.workcenter', string='Production Line', index='btree_not_null', check_company=True, ondelete='restrict',
        domain="[('plant_id', '=', plant_id)]",
        help="Production line or area. Empty = the whole plant.")
    task_type = fields.Selection(
        [('cleaning', 'Cleaning'), ('sanitizing', 'Cleaning and sanitizing'),
         ('allergen', 'Allergen changeover'), ('deep', 'Deep clean')],
        string='Type', required=True, default='sanitizing')
    validity_hours = fields.Integer(
        string='Valid for (hours)', default=24, required=True,
        help="After a verified cleaning the line stays ready for this many hours.")
    atp_required = fields.Boolean(string='Swab (ATP) test', help="A swab result is recorded and checked against the limit.")
    atp_limit = fields.Float(string='Swab limit (RLU)', help="Highest accepted reading, in relative light units.")
    gate_stage_start = fields.Boolean(
        string='Block production start', default=True,
        help="A production stage cannot start on this line unless the line is ready.")
    step_ids = fields.One2many('fp.sanitation.plan.step', 'plan_id', string='Checklist', copy=True)
    log_ids = fields.One2many('fp.sanitation.log', 'plan_id', string='Cleaning records')
    log_count = fields.Integer(compute='_compute_log_count')
    ready_until = fields.Datetime(compute='_compute_readiness', store=True, help="End of the latest verified cleaning.")
    readiness = fields.Selection(
        [('ready', 'Ready'), ('not_ready', 'Not ready'), ('failed', 'Last cleaning failed')],
        compute='_compute_readiness_state', search='_search_readiness')
    company_id = fields.Many2one('res.company', required=True, index=True, default=lambda self: self.env.company)

    @api.constrains('plant_id', 'line_id')
    def _check_line_in_plant(self):
        for plan in self:
            if plan.line_id and plan.line_id.plant_id != plan.plant_id:
                raise ValidationError(self.env._(
                    "Line %(line)s does not belong to plant %(plant)s.",
                    line=plan.line_id.display_name, plant=plan.plant_id.display_name or '-'))

    @api.constrains('validity_hours', 'atp_required', 'atp_limit')
    def _check_values(self):
        for plan in self:
            if plan.validity_hours <= 0:
                raise UserError(self.env._("A cleaning must stay valid for at least one hour."))
            if plan.atp_required and plan.atp_limit <= 0:
                raise UserError(self.env._("Give the swab limit for %s.", plan.name))

    @api.depends('log_ids')
    def _compute_log_count(self):
        counts = dict(self.env['fp.sanitation.log']._read_group([('plan_id', 'in', self.ids)], ['plan_id'], ['__count']))
        for plan in self:
            plan.log_count = counts.get(plan, 0)

    @api.depends('log_ids.state', 'log_ids.valid_until')
    def _compute_readiness(self):
        for plan in self:
            plan.ready_until = max(
                plan.log_ids.filtered(lambda log: log.state == 'verified').mapped('valid_until') or [False])

    @api.depends('ready_until', 'log_ids.state')
    @api.depends_context('uid')
    def _compute_readiness_state(self):
        now = fields.Datetime.now()
        for plan in self:
            plan.readiness = plan._fp_readiness_on(now)

    def _fp_readiness_on(self, now):
        self.ensure_one()
        if self.ready_until and self.ready_until >= now:
            return 'ready'
        latest = max(self.log_ids, key=lambda log: (log.start_date or log.create_date, log.id), default=None)
        return 'failed' if latest and latest.state == 'failed' else 'not_ready'

    def _search_readiness(self, operator, value):
        if operator not in ('=', '!=', 'in', 'not in'):
            raise UserError(self.env._("Unsupported search on Readiness."))
        now = fields.Datetime.now()
        wanted = {value} if isinstance(value, str) else set(value or [])
        plans = self.sudo().with_context(active_test=False).search([])
        matching = plans.filtered(lambda plan: plan._fp_readiness_on(now) in wanted)
        return [('id', 'not in' if operator in ('!=', 'not in') else 'in', matching.ids)]

    def action_new_log(self):
        """Start a cleaning: the record is created now, with the checklist of this plan."""
        self.ensure_one()
        log = self.env['fp.sanitation.log'].create({'plan_id': self.id})
        return {
            'type': 'ir.actions.act_window', 'name': log.name,
            'res_model': 'fp.sanitation.log', 'res_id': log.id, 'view_mode': 'form', 'target': 'current',
        }

    def action_view_logs(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window', 'name': self.env._("Cleaning records"),
            'res_model': 'fp.sanitation.log', 'view_mode': 'list,form',
            'domain': [('plan_id', '=', self.id)], 'context': {'default_plan_id': self.id},
        }

    @api.model
    def _fp_plans_for(self, plant, line):
        """Active plans that cover a plant and, when given, a line (a plan with no line covers the whole plant)."""
        domain = [('plant_id', '=', plant.id), ('gate_stage_start', '=', True)]
        plans = self.sudo().search(domain)
        return plans.filtered(lambda plan: not plan.line_id or plan.line_id == line)


class FpSanitationPlanStep(models.Model):
    _name = 'fp.sanitation.plan.step'
    _description = 'Sanitation Plan Step'
    _order = 'plan_id, sequence, id'

    plan_id = fields.Many2one('fp.sanitation.plan', required=True, ondelete='cascade', index=True)
    sequence = fields.Integer(default=10)
    name = fields.Char(string='Step', required=True, translate=True)
    mandatory = fields.Boolean(default=True, help="The cleaning cannot be completed without this step.")
    company_id = fields.Many2one(related='plan_id.company_id', store=True, index=True)


class FpSanitationLog(models.Model):
    """One cleaning of a line: the checklist done, the swab result and the
    verification by a second person. Only a verified cleaning makes the line ready."""

    _name = 'fp.sanitation.log'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'fp.audit.mixin']
    _description = 'Cleaning Record'
    _order = 'start_date desc, id desc'
    _check_company_auto = True
    _fp_audit_state_field = 'state'

    name = fields.Char(copy=False, readonly=True, default='New')
    plan_id = fields.Many2one(
        'fp.sanitation.plan', string='Sanitation plan', required=True, index=True, ondelete='restrict',
        check_company=True)
    plant_id = fields.Many2one(related='plan_id.plant_id', store=True, index=True)
    line_id = fields.Many2one(related='plan_id.line_id', store=True, index='btree_not_null')
    task_type = fields.Selection(related='plan_id.task_type', store=True)
    start_date = fields.Datetime(string='Started', required=True, default=fields.Datetime.now, index=True)
    end_date = fields.Datetime(string='Finished', readonly=True, copy=False)
    performed_by = fields.Many2one('res.users', string='Cleaned by', required=True, default=lambda self: self.env.user)
    line_ids = fields.One2many('fp.sanitation.log.line', 'log_id', string='Checklist', copy=False)
    atp_required = fields.Boolean(related='plan_id.atp_required')
    atp_limit = fields.Float(related='plan_id.atp_limit')
    atp_result = fields.Float(string='Swab result (RLU)')
    state = fields.Selection(
        [('draft', 'In progress'), ('done', 'To verify'), ('verified', 'Verified'), ('failed', 'Failed')],
        default='draft', required=True, readonly=True, copy=False, tracking=True, index=True)
    verified_by = fields.Many2one('res.users', readonly=True, copy=False)
    verified_date = fields.Datetime(readonly=True, copy=False)
    verification_note = fields.Text()
    valid_until = fields.Datetime(readonly=True, copy=False, index=True)
    note = fields.Text()
    company_id = fields.Many2one(related='plan_id.company_id', store=True, index=True)

    @api.onchange('plan_id')
    def _onchange_plan_id(self):
        """Show the checklist of the chosen plan as soon as it is picked, before the record is saved."""
        self.line_ids = [fields.Command.clear()] + [fields.Command.create({
            'sequence': step.sequence, 'name': step.name, 'mandatory': step.mandatory,
        }) for step in self.plan_id.step_ids]

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', 'New') in ('New', False):
                vals['name'] = self.env['ir.sequence'].next_by_code('fp.sanitation.log') or 'New'
        logs = super().create(vals_list)
        for log in logs.filtered(lambda rec: not rec.line_ids):
            log._fp_fill_checklist()
        return logs

    def _fp_fill_checklist(self):
        self.ensure_one()
        self.env['fp.sanitation.log.line'].create([{
            'log_id': self.id, 'sequence': step.sequence, 'name': step.name, 'mandatory': step.mandatory,
        } for step in self.plan_id.step_ids])

    def write(self, vals):
        locked = {'plan_id', 'start_date', 'performed_by', 'atp_result'}
        if locked & set(vals) and self.filtered(lambda log: log.state in LOG_LOCKED_STATES + ('done',)):
            raise UserError(self.env._("A cleaning record that is done cannot be changed. Start a new one."))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_worked(self):
        if self.filtered(lambda log: log.state != 'draft'):
            raise UserError(self.env._("Only a cleaning record in progress can be deleted."))

    def _check_verifier(self):
        """The person who did the cleaning, a Food Safety Admin or a Food Processing Manager can verify it."""
        if self.env.su or any(self.env.user.has_group(xmlid) for xmlid in VERIFIER_GROUPS):
            return
        if self.filtered(lambda log: log.performed_by != self.env.user):
            raise UserError(self.env._(
                "Only the person who did the cleaning, a Food Safety Admin or a Food Processing Manager can verify it."))

    def action_done(self):
        for log in self:
            if log.state != 'draft':
                raise UserError(self.env._("Only a cleaning in progress can be completed."))
            missing = log.line_ids.filtered(lambda line: line.mandatory and not line.done)
            if missing:
                raise UserError(self.env._(
                    "Complete the mandatory steps first:\n%s", '\n'.join(missing.mapped('name'))))
            if log.atp_required and not log.atp_result:
                raise UserError(self.env._("Enter the swab result first."))
            failed = log.atp_required and log.atp_result > log.atp_limit
            log.write({
                'state': 'failed' if failed else 'done',
                'end_date': fields.Datetime.now(),
            })
            if failed:
                body = self.env._(
                    "Swab result %(result).1f RLU is above the limit %(limit).1f RLU after cleaning %(plan)s. "
                    "Clean the line again.", result=log.atp_result, limit=log.atp_limit, plan=log.plan_id.name)
                log.message_post(body=body)
                self.env['fp.alert'].notify('sanitation_failed', log, plant=log.plant_id or None, body=body)
        return True

    def action_verify(self):
        self._check_verifier()
        for log in self:
            if log.state != 'done':
                raise UserError(self.env._("Only a completed cleaning can be verified."))
            verified = fields.Datetime.now()
            log.write({
                'state': 'verified', 'verified_by': self.env.user.id, 'verified_date': verified,
                'valid_until': verified + timedelta(hours=log.plan_id.validity_hours),
            })
        return True

    def action_reject(self):
        """The verifier does not accept the cleaning."""
        self._check_verifier()
        for log in self:
            if log.state != 'done':
                raise UserError(self.env._("Only a completed cleaning can be rejected."))
            if not (log.verification_note or '').strip():
                raise UserError(self.env._("Write why the cleaning is not accepted in 'Verification note' first."))
        self.write({'state': 'failed'})
        return True


class FpSanitationLogLine(models.Model):
    _name = 'fp.sanitation.log.line'
    _description = 'Cleaning Record Step'
    _order = 'log_id, sequence, id'

    log_id = fields.Many2one('fp.sanitation.log', required=True, ondelete='cascade', index=True)
    sequence = fields.Integer(default=10)
    name = fields.Char(string='Step', required=True)
    mandatory = fields.Boolean(default=True)
    done = fields.Boolean()
    note = fields.Char()
    state = fields.Selection(related='log_id.state')

    def write(self, vals):
        if self.filtered(lambda line: line.log_id.state != 'draft') and (
                {'done', 'name', 'mandatory'} & set(vals)):
            raise UserError(self.env._("The checklist of a completed cleaning cannot be changed."))
        return super().write(vals)
