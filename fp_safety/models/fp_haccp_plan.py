# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

PLAN_MANAGER_GROUPS = ('fp_safety.group_fp_food_safety', 'fp_base.group_fp_manager')


class FpHaccpPlan(models.Model):
    """HACCP plan of a product (or a group of products) on a plant and line:
    process steps, hazard analysis and the critical control points."""

    _name = 'fp.haccp.plan'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'fp.audit.mixin']
    _description = 'HACCP Plan'
    _order = 'id desc'
    _check_company_auto = True
    _fp_audit_fields = ('name', 'plant_id', 'line_id', 'product_tmpl_ids', 'significance_threshold')
    _fp_audit_state_field = 'state'

    name = fields.Char(string='Plan name', required=True, tracking=True)
    reference = fields.Char(copy=False, readonly=True, default='New')
    full_reference = fields.Char(
        string='Plan reference', compute='_compute_full_reference',
        help="Plan number with its version, e.g. HACCP/V1/001, HACCP/V2/001.")
    state = fields.Selection(
        [('draft', 'Draft'), ('active', 'Active'), ('retired', 'Retired')],
        default='draft', required=True, readonly=True, copy=False, tracking=True, index=True,
    )
    product_tmpl_ids = fields.Many2many(
        'product.template', 'fp_haccp_plan_product_rel', 'plan_id', 'product_tmpl_id',
        string='Products', domain=[('fp_is_food', '=', True)], check_company=True,
    )
    plant_id = fields.Many2one('stock.warehouse', string='Plant', index='btree_not_null', check_company=True)
    line_id = fields.Many2one(
        'mrp.workcenter', string='Production Line', index='btree_not_null', check_company=True, ondelete='restrict',
        domain="[('plant_id', '=', plant_id)]",
        help="Production line or area the plan covers. Empty = the whole plant.")
    responsible_id = fields.Many2one(
        'res.users', string='Responsible', default=lambda self: self.env.user, tracking=True,
    )
    significance_threshold = fields.Integer(
        string='Significant from score', default=8, required=True,
        help="A hazard is significant when severity x likelihood (1-25) reaches this score.",
    )
    scope_note = fields.Text(string='Scope and intended use')
    version = fields.Integer(string='Version', default=1, readonly=True, copy=False, tracking=True)
    previous_plan_id = fields.Many2one(
        'fp.haccp.plan', string='Revision of', readonly=True, copy=False, index='btree_not_null',
        ondelete='restrict', check_company=True)
    revision_note = fields.Text(
        string='Reason for change', tracking=True,
        help="Why this revision was made. Required before a revision (version 2 and up) can be activated.")
    revision_count = fields.Integer(string='Versions', compute='_compute_revision_count')
    step_ids = fields.One2many('fp.haccp.step', 'plan_id', string='Process steps', copy=True)
    hazard_line_ids = fields.One2many(
        'fp.haccp.hazard.line', 'plan_id', string='Hazard analysis', copy=False)
    plan_ccp_ids = fields.One2many('fp.haccp.plan.ccp', 'plan_id', string='Critical control points')
    step_count = fields.Integer(compute='_compute_counts')
    ccp_count = fields.Integer(compute='_compute_counts')
    activated_by = fields.Many2one('res.users', readonly=True, copy=False)
    activated_date = fields.Datetime(readonly=True, copy=False)
    company_id = fields.Many2one('res.company', required=True, index=True, default=lambda self: self.env.company)

    @api.constrains('plant_id', 'line_id')
    def _check_line_in_plant(self):
        for plan in self:
            if plan.line_id and plan.line_id.plant_id != plan.plant_id:
                raise ValidationError(self.env._(
                    "Line %(line)s does not belong to plant %(plant)s.",
                    line=plan.line_id.display_name, plant=plan.plant_id.display_name or '-'))

    @api.depends('step_ids', 'plan_ccp_ids')
    def _compute_counts(self):
        for plan in self:
            plan.step_count = len(plan.step_ids)
            plan.ccp_count = len(plan.plan_ccp_ids)

    def _compute_revision_count(self):
        for plan in self:
            plan.revision_count = self.with_context(active_test=False).search_count(
                [('reference', '=', plan.reference), ('company_id', '=', plan.company_id.id)])

    @api.depends('reference', 'version')
    def _compute_full_reference(self):
        for plan in self:
            prefix, sep, number = (plan.reference or '').rpartition('/')
            plan.full_reference = "%sV%s/%s" % (prefix + sep, plan.version, number) if sep else plan.reference

    @api.depends('full_reference', 'name')
    def _compute_display_name(self):
        for plan in self:
            plan.display_name = "%s - %s" % (plan.full_reference or '', plan.name or '')

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('reference', 'New') == 'New':
                vals['reference'] = self.env['ir.sequence'].next_by_code('fp.haccp.plan') or 'New'
        return super().create(vals_list)

    def unlink(self):
        if self.filtered(lambda plan: plan.state != 'draft'):
            raise UserError(self.env._("Only a draft plan can be deleted. Retire it instead."))
        return super().unlink()

    def copy_data(self, default=None):
        default = dict(default or {}, reference='New')
        return super().copy_data(default)

    # ----- lifecycle -----------------------------------------------------

    def _check_plan_manager(self):
        if not (self.env.su or any(self.env.user.has_group(xmlid) for xmlid in PLAN_MANAGER_GROUPS)):
            raise UserError(self.env._("Only a Food Safety Admin or a Food Processing Manager can do this."))

    def _check_ready(self):
        """Raise a UserError listing everything that stops the plan from being activated."""
        self.ensure_one()
        problems = []
        if not self.step_ids:
            problems.append(self.env._("Add at least one process step."))
        for step in self.step_ids:
            for line in step.hazard_line_ids.filtered('significant'):
                if not (line.control_measure or line.plan_ccp_ids):
                    problems.append(self.env._(
                        "Step '%(step)s': significant hazard '%(hazard)s' has no control measure or CCP.",
                        step=step.name, hazard=line.hazard_id.display_name))
        for plan_ccp in self.plan_ccp_ids:
            if not plan_ccp.hazard_line_ids:
                problems.append(self.env._("%s controls no hazard of its step.", plan_ccp.name))
        clash = self._find_active_clash()
        if clash:
            problems.append(self.env._(
                "Product(s) already covered by active plan %(plan)s on the same plant and line.",
                plan=clash.reference))
        if problems:
            raise UserError(self.env._("Plan %(plan)s cannot be activated:\n%(problems)s",
                                       plan=self.reference, problems='\n'.join(problems)))

    def _find_active_clash(self):
        self.ensure_one()
        if not self.product_tmpl_ids:
            return self.browse()
        return self.search([
            ('id', '!=', self.id), ('state', '=', 'active'), ('company_id', '=', self.company_id.id),
            ('reference', '!=', self.reference),
            ('plant_id', '=', self.plant_id.id), ('line_id', '=', self.line_id.id),
            ('product_tmpl_ids', 'in', self.product_tmpl_ids.ids),
        ], limit=1)

    def action_add_step(self):
        """Open the step form in a dialog, to enter a step with its hazards and CCPs together."""
        self.ensure_one()
        if self.state != 'draft':
            raise UserError(self.env._("Only a draft plan can be changed."))
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._("New process step"),
            'res_model': 'fp.haccp.step',
            'view_mode': 'form',
            'views': [(self.env.ref('fp_safety.fp_haccp_step_view_form').id, 'form')],
            'target': 'new',
            'context': {'default_plan_id': self.id},
        }

    def action_activate(self):
        self._check_plan_manager()
        for plan in self:
            if plan.state != 'draft':
                raise UserError(self.env._("Only a draft plan can be activated."))
            if plan.version > 1 and not (plan.revision_note or '').strip():
                raise UserError(self.env._("Enter the reason for change before activating a new revision."))
            plan._check_ready()
        for plan in self:
            # A new version replaces the live version of the same plan.
            self.search([
                ('reference', '=', plan.reference), ('company_id', '=', plan.company_id.id),
                ('state', '=', 'active'), ('id', '!=', plan.id),
            ]).write({'state': 'retired'})
        self.write({'state': 'active', 'activated_by': self.env.user.id, 'activated_date': fields.Datetime.now()})
        return True

    def action_retire(self):
        self._check_plan_manager()
        self.filtered(lambda plan: plan.state == 'active').write({'state': 'retired'})
        return True

    def action_set_draft(self):
        self._check_plan_manager()
        for plan in self.filtered(lambda plan: plan.state in ('active', 'retired')):
            newer = self.search([
                ('reference', '=', plan.reference), ('company_id', '=', plan.company_id.id),
                ('version', '>', plan.version)], limit=1)
            if newer:
                raise UserError(self.env._(
                    "Version %(new)s of %(ref)s exists, so version %(old)s cannot go back to draft.",
                    new=newer.version, ref=plan.reference, old=plan.version))
        self.filtered(lambda plan: plan.state in ('active', 'retired')).write({
            'state': 'draft', 'activated_by': False, 'activated_date': False})
        return True

    # ----- versions ------------------------------------------------------

    def _revision_values(self):
        self.ensure_one()
        return {
            'name': self.name,
            'reference': self.reference,
            'version': self.version + 1,
            'previous_plan_id': self.id,
            'product_tmpl_ids': [(6, 0, self.product_tmpl_ids.ids)],
            'plant_id': self.plant_id.id,
            'line_id': self.line_id.id,
            'responsible_id': self.responsible_id.id,
            'significance_threshold': self.significance_threshold,
            'scope_note': self.scope_note,
            'company_id': self.company_id.id,
        }

    def action_new_revision(self):
        """Copy this plan into a draft of the next version: steps, hazard analysis and CCPs."""
        self.ensure_one()
        self._check_plan_manager()
        if self.state == 'draft':
            raise UserError(self.env._("A draft plan can be edited directly."))
        if self.search_count([
            ('reference', '=', self.reference), ('company_id', '=', self.company_id.id),
            ('version', '>', self.version),
        ]):
            raise UserError(self.env._("A newer version of %s already exists. Revise that one.", self.reference))
        new_plan = self.create(self._revision_values())
        line_map = {}
        step_map = {}
        for step in self.step_ids:
            new_step = self.env['fp.haccp.step'].create({
                'plan_id': new_plan.id, 'sequence': step.sequence,
                'name': step.name, 'description': step.description})
            step_map[step.id] = new_step
            for line in step.hazard_line_ids:
                line_map[line.id] = self.env['fp.haccp.hazard.line'].create({
                    'step_id': new_step.id, 'hazard_id': line.hazard_id.id,
                    'severity': line.severity, 'likelihood': line.likelihood,
                    'control_measure': line.control_measure})
        for ccp in self.plan_ccp_ids.sorted('number'):
            self.env['fp.haccp.plan.ccp'].create({
                'step_id': step_map[ccp.step_id.id].id, 'ccp_id': ccp.ccp_id.id,
                'number': ccp.number,
                'hazard_line_ids': [(6, 0, [line_map[line.id].id for line in ccp.hazard_line_ids])],
                'parameter_id': ccp.parameter_id.id, 'limit_type': ccp.limit_type,
                'min_limit': ccp.min_limit, 'max_limit': ccp.max_limit,
                'monitoring_method': ccp.monitoring_method, 'corrective_action': ccp.corrective_action,
                'monitoring_frequency': ccp.monitoring_frequency,
                'responsible_id': ccp.responsible_id.id, 'verification': ccp.verification})
        new_plan.message_post(body=self.env._("Revision of version %(v)s created from %(plan)s.",
                                              v=self.version, plan=self.display_name))
        return {
            'type': 'ir.actions.act_window', 'res_model': 'fp.haccp.plan',
            'res_id': new_plan.id, 'view_mode': 'form',
        }

    def action_view_versions(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window', 'name': self.env._("Versions of %s", self.reference),
            'res_model': 'fp.haccp.plan', 'view_mode': 'list,form',
            'domain': [('reference', '=', self.reference), ('company_id', '=', self.company_id.id)],
            'context': {'search_default_active': 0},
        }
