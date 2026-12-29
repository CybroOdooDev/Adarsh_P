# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
import math
from datetime import timedelta

from odoo import Command, api, fields, models
from odoo.exceptions import UserError, ValidationError

from odoo.addons.fp_base.models.fp_quality_spec import TEST_TYPES

# Set by the workflow methods, so that they may write what users may not.
SYSTEM_CONTEXT = 'fp_shelf_life_system_update'


class FpShelfLifeStudy(models.Model):
    """Test samples of a recipe version over time to establish how many days the product keeps."""

    _name = 'fp.shelf.life.study'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'fp.audit.mixin']
    _description = 'Shelf-Life Study'
    _order = 'id desc'
    _check_company_auto = True
    _fp_audit_fields = (
        'version_id', 'study_type', 'storage_class_id', 'storage_temperature', 'test_temperature', 'q10',
        'target_days', 'safety_margin_pct', 'start_date', 'approved_days', 'approved_by', 'approved_date',
        'approval_reason', 'reject_reason',
    )
    _fp_audit_state_field = 'state'

    # What the study tests: fixed once it has started.
    _PLAN_FIELDS = {
        'version_id', 'study_type', 'storage_class_id', 'storage_temperature', 'test_temperature',
        'q10', 'target_days', 'safety_margin_pct', 'start_date', 'criterion_ids', 'test_day_ids',
    }
    # Only changed by the workflow buttons.
    _WORKFLOW_FIELDS = {
        'state', 'approved_by', 'approved_date', 'approval_reason', 'reject_reason', 'formula_snapshot',
        'finish_date',
    }

    name = fields.Char(string='Reference', default='New', required=True, readonly=True, copy=False, index=True)
    version_id = fields.Many2one(
        'fp.recipe.version', string='Recipe Version', required=True, ondelete='restrict', index=True,
        domain="[('state', '!=', 'obsolete')]", tracking=True,
        help="The formula being tested. A shelf life is only valid for the version it was tested on.",
    )
    recipe_id = fields.Many2one(related='version_id.recipe_id', store=True, index=True, string='Recipe')
    product_tmpl_id = fields.Many2one(related='version_id.product_tmpl_id', store=True, index=True, string='Product')
    plant_id = fields.Many2one(related='version_id.plant_id', store=True, index=True, string='Plant')
    company_id = fields.Many2one(related='version_id.company_id', store=True, index=True, string='Company')
    responsible_id = fields.Many2one(
        'res.users', string='Responsible', default=lambda self: self.env.user, tracking=True)
    state = fields.Selection([
        ('draft', 'Draft'),
        ('running', 'In Progress'),
        ('done', 'To Approve'),
        ('approved', 'Approved'),
        ('rejected', 'Rejected'),
    ], default='draft', required=True, readonly=True, copy=False, index=True, tracking=True)

    study_type = fields.Selection(
        [('real_time', 'Real Time'), ('accelerated', 'Accelerated')], default='real_time', required=True, tracking=True,
        help="Real time: samples are kept in the normal storage condition.\n"
             "Accelerated: samples are kept warmer so they age faster, and the result is converted to normal storage.",
    )
    storage_class_id = fields.Many2one(
        'fp.storage.class', string='Storage Condition', compute='_compute_storage_class_id', store=True, readonly=False,
        precompute=True, copy=False,
        help="Storage class of the product; change it on the product. Only a study made for the storage condition of the "
             "product sets the expiry of the product.",
    )
    storage_temperature = fields.Float(
        string='Storage Temperature (°C)', compute='_compute_storage_temperature', store=True, readonly=False,
        precompute=True, copy=False, help="Warmest temperature of the storage condition.",
    )
    test_temperature = fields.Float(string='Test Temperature (°C)', help="Temperature the samples are kept at.")
    q10 = fields.Float(
        string='Q10', default=2.0, help="How many times faster the product spoils when it is kept 10 °C warmer.")
    acceleration_factor = fields.Float(
        compute='_compute_acceleration_factor', store=True, digits=(16, 3),
        help="One day of testing stands for this many days of normal storage.",
    )

    target_days = fields.Integer(string='Target Shelf Life (days)', required=True, default=30, tracking=True)
    safety_margin_pct = fields.Float(
        string='Safety Margin (%)', default=10.0, help="Taken off the tested shelf life to get the recommended one.")
    start_date = fields.Date(default=fields.Date.context_today, copy=False, tracking=True, help="Day 0 of the study.")
    criterion_ids = fields.One2many('fp.shelf.life.criterion', 'study_id', string='Acceptance Criteria', copy=True)
    test_day_ids = fields.One2many('fp.shelf.life.test.day', 'study_id', string='Test Days', copy=True)
    result_ids = fields.One2many('fp.shelf.life.result', 'study_id', string='Results', copy=False)
    notes = fields.Html(string='Conclusion and Notes', copy=False)

    next_test_date = fields.Date(compute='_compute_outcome', store=True, string='Next Test')
    failed_day = fields.Integer(compute='_compute_outcome', store=True, string='Failed on Day')
    has_failed = fields.Boolean(compute='_compute_outcome', store=True)
    finish_date = fields.Date(string='Testing Finished On', readonly=True, copy=False)
    validated_days = fields.Integer(
        compute='_compute_outcome', store=True, string='Tested Shelf Life (days)',
        help="Last test day that passed with no failed or untested day before it, converted to normal storage. "
             "1 day when only day 0 passed: the product may be sold on the day it is made.",
    )
    recommended_days = fields.Integer(
        compute='_compute_outcome', store=True, string='Recommended Shelf Life (days)',
        help="Tested shelf life minus the safety margin.",
    )
    approved_days = fields.Integer(string='Shelf Life to Approve (days)', copy=False, tracking=True)
    formula_snapshot = fields.Text(readonly=True, copy=False)
    formula_changed = fields.Boolean(compute='_compute_formula_changed')

    approved_by = fields.Many2one('res.users', readonly=True, copy=False)
    approved_date = fields.Datetime(string='Approved On', readonly=True, copy=False)
    approval_reason = fields.Text(readonly=True, copy=False)
    reject_reason = fields.Text(string='Rejection Reason', readonly=True, copy=False)

    # -------------------------------------------------------------------------
    # COMPUTES AND CONSTRAINTS
    # -------------------------------------------------------------------------

    @api.depends('version_id.product_tmpl_id.fp_storage_class_id')
    def _compute_storage_class_id(self):
        """Follow the product while the study is a draft; a started study keeps what it was tested for."""
        for study in self:
            draft = study.state == 'draft'
            study.storage_class_id = (
                study.version_id.product_tmpl_id.fp_storage_class_id if draft else study.storage_class_id)

    @api.depends('storage_class_id.max_temperature')
    def _compute_storage_temperature(self):
        for study in self:
            draft = study.state == 'draft'
            study.storage_temperature = (
                study.storage_class_id.max_temperature if draft else study.storage_temperature)

    @api.depends('study_type', 'q10', 'storage_temperature', 'test_temperature')
    def _compute_acceleration_factor(self):
        for study in self:
            if study.study_type == 'accelerated' and study.q10 > 0:
                study.acceleration_factor = study.q10 ** ((study.test_temperature - study.storage_temperature) / 10.0)
            else:
                study.acceleration_factor = 1.0

    @api.depends('state', 'acceleration_factor', 'safety_margin_pct',
                 'test_day_ids.state', 'test_day_ids.day', 'test_day_ids.planned_date')
    def _compute_outcome(self):
        for study in self:
            passed_day = None
            failed = pending = self.env['fp.shelf.life.test.day']
            for test_day in study.test_day_ids.sorted('day'):
                if test_day.state == 'fail':
                    failed = test_day
                    break
                if test_day.state != 'pass':
                    pending = test_day
                    break
                passed_day = test_day.day
            # the small term absorbs float noise such as 62.99999 for 63
            tested = math.floor((passed_day or 0) * study.acceleration_factor + 1e-6)
            recommended = math.floor(tested * (1 - study.safety_margin_pct / 100.0) + 1e-6)
            # good on day 0: may be sold on the day it is made
            at_least = 0 if passed_day is None else 1
            study.validated_days = max(tested, at_least)
            study.recommended_days = max(recommended, at_least)
            study.has_failed = bool(failed)
            study.failed_day = failed.day
            study.next_test_date = pending.planned_date if study.state == 'running' else False

    @api.depends('formula_snapshot', 'version_id.batch_size', 'version_id.formulation_mode',
                 'version_id.line_ids.product_id', 'version_id.line_ids.quantity', 'version_id.line_ids.percentage',
                 'version_id.line_ids.uom_id', 'version_id.stage_ids.name')
    def _compute_formula_changed(self):
        for study in self:
            study.formula_changed = bool(study.formula_snapshot) and (
                study.formula_snapshot != study.version_id._fp_formula_signature())

    @api.constrains('study_type', 'q10', 'storage_temperature', 'test_temperature')
    def _check_acceleration(self):
        for study in self.filtered(lambda s: s.study_type == 'accelerated'):
            if study.q10 <= 1:
                raise ValidationError(self.env._("Q10 must be greater than 1 for an accelerated study."))
            if study.test_temperature <= study.storage_temperature:
                raise ValidationError(self.env._(
                    "An accelerated study keeps the samples warmer than normal storage: "
                    "the test temperature must be above the storage temperature."))

    @api.constrains('target_days', 'safety_margin_pct')
    def _check_target(self):
        for study in self:
            if study.target_days <= 0:
                raise ValidationError(self.env._("The target shelf life must be at least one day."))
            if not 0 <= study.safety_margin_pct < 100:
                raise ValidationError(self.env._("The safety margin must be from 0% to less than 100%."))

    # -------------------------------------------------------------------------
    # CRUD
    # -------------------------------------------------------------------------

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not self.env.context.get(SYSTEM_CONTEXT) and vals.get('state', 'draft') != 'draft':
                raise UserError(self.env._("A shelf-life study always starts as Draft."))
            if vals.get('name', 'New') == 'New':
                vals['name'] = self.env['ir.sequence'].next_by_code('fp.shelf.life.study') or 'New'
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.context.get(SYSTEM_CONTEXT):
            if self._WORKFLOW_FIELDS & vals.keys():
                raise UserError(self.env._("Use the buttons of the study to change its status."))
            for study in self:
                if self._PLAN_FIELDS & vals.keys() and study.state != 'draft':
                    raise UserError(self.env._(
                        "The plan of study %s cannot change after it has started. Duplicate the study instead.",
                        study.name))
                if 'approved_days' in vals and study.state != 'done':
                    raise UserError(self.env._(
                        "The shelf life of study %s can only be set when testing is finished.", study.name))
                if 'notes' in vals and study.state in ('approved', 'rejected'):
                    raise UserError(self.env._("Study %s is closed and cannot be edited.", study.name))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_only_draft(self):
        if self.filtered(lambda study: study.state != 'draft'):
            raise UserError(self.env._("Only draft shelf-life studies can be deleted; started ones are kept as evidence."))

    # -------------------------------------------------------------------------
    # WORKFLOW
    # -------------------------------------------------------------------------

    def _system(self, reason=None):
        return self.with_context(**{SYSTEM_CONTEXT: True, 'fp_reason': reason or self.env.context.get('fp_reason')})

    def _assert_state(self, *states):
        labels = dict(self._fields['state']._description_selection(self.env))
        for study in self:
            if study.state not in states:
                raise UserError(self.env._(
                    "This cannot be done on study %(name)s: it is %(state)s.",
                    name=study.name, state=labels[study.state]))

    def _find_qc_template(self):
        """Latest active Recipe Product QC template of the product, else the latest one without a product."""
        self.ensure_one()
        products = self.version_id.product_id or self.product_tmpl_id.product_variant_ids
        templates = self.env['fp.quality.test.template'].with_context(active_test=True).search([
            ('check_type', '=', 'recipe'), ('line_ids', '!=', False),
            ('product_id', 'in', [*products.ids, False]), ('company_id', 'in', [self.company_id.id, False]),
        ], order='id desc')
        return (templates.filtered('product_id') or templates)[:1]

    def action_load_criteria(self):
        """Copy all the tests of the QC template of the product."""
        self._assert_state('draft')
        fnames = ('sequence', 'name', 'test_type', 'method', 'unit', 'has_min', 'min_value', 'has_max', 'max_value')
        for study in self:
            template = study._find_qc_template()
            if not template:
                raise UserError(self.env._(
                    "No active QC template found for %s.\n\nPlease add the acceptance criteria manually.",
                    study.product_tmpl_id.display_name))
            known = {criterion.name: criterion for criterion in study.criterion_ids}
            commands = []
            for line in template.line_ids:
                criterion = known.get(line.name)
                if not criterion:
                    commands.append(Command.create({
                        'parameter_id': line.parameter_id.id, 'from_template': True,
                        **{fname: line[fname] for fname in fnames}}))
                elif not criterion.from_template and criterion.parameter_id == line.parameter_id and all(
                        criterion[fname] == line[fname] for fname in fnames if fname != 'sequence'):
                    # the same test, loaded before the origin was kept
                    commands.append(Command.update(criterion.id, {'from_template': True}))
            study.criterion_ids = commands
        return True

    def action_plan_test_days(self):
        """Replace the test days by day 0 and four even steps that prove the target with its safety margin."""
        self._assert_state('draft')
        for study in self:
            needed = study.target_days / (1 - study.safety_margin_pct / 100.0)
            last_day = math.ceil(needed / study.acceleration_factor - 1e-6)
            days = sorted({0, last_day} | {round(last_day * step / 4) for step in (1, 2, 3)})
            study.test_day_ids = [Command.clear()] + [Command.create({'day': day}) for day in days]
        return True

    def action_start(self):
        self.env['fp.recipe.version']._assert_rnd_user_or_qa()
        self._assert_state('draft')
        for study in self:
            if study.study_type == 'accelerated' and not study.storage_class_id:
                raise UserError(self.env._(
                    "An accelerated study needs the normal storage temperature.\n\n"
                    "Please set the Storage Class on the product %s first.", study.product_tmpl_id.display_name))
            if study.version_id.state == 'draft':
                raise UserError(self.env._(
                    "Move %s to R&D Trial first: a draft formula can still change.", study.version_id.display_name))
            if study.version_id.state == 'obsolete':
                raise UserError(self.env._("%s is obsolete.", study.version_id.display_name))
            if not study.start_date:
                raise UserError(self.env._("Set the start date of the study."))
            if not study.criterion_ids:
                raise UserError(self.env._("Add at least one acceptance criterion."))
            if not any(test_day.day > 0 for test_day in study.test_day_ids):
                raise UserError(self.env._("Add at least one test day after day 0."))
            system = study._system()
            self.env['fp.shelf.life.result'].with_context(system.env.context).create([
                {'test_day_id': test_day.id, 'criterion_id': criterion.id}
                for test_day in study.test_day_ids for criterion in study.criterion_ids
            ])
            system.write({'state': 'running', 'formula_snapshot': study.version_id._fp_formula_signature()})
        return True

    def action_open_finish_wizard(self):
        """Show what finishing today means, before the study is closed."""
        self.ensure_one()
        self._check_can_complete()
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._("Finish Testing"),
            'res_model': 'fp.shelf.life.finish.wizard',
            'view_mode': 'form',
            'views': [(False, 'form')],
            'target': 'new',
            'context': {'default_study_id': self.id},
        }

    def _check_can_complete(self):
        self.env['fp.recipe.version']._assert_rnd_user_or_qa()
        self._assert_state('running')
        for study in self:
            test_days = study.test_day_ids.sorted('day')
            if study.has_failed:
                relevant = test_days.filtered(lambda d: d.day < study.failed_day)
            else:
                started = test_days.filtered(lambda d: any(r.state != 'pending' for r in d.result_ids))
                if not started:
                    raise UserError(self.env._("Record the results of at least one test day first."))
                relevant = test_days.filtered(lambda d: d.day <= started[-1].day)
            missing = relevant.filtered(lambda d: d.state == 'pending')
            if missing:
                raise UserError(self.env._(
                    "Results are missing on day %s.", ', '.join(str(day) for day in missing.mapped('day'))))

    def action_complete(self):
        """Finish testing today, either after the last test day, after a failure or early."""
        self._check_can_complete()
        for study in self:
            system = study._system()
            system.test_day_ids.filtered(lambda d: d.state == 'pending').skipped = True
            system.write({
                'state': 'done', 'approved_days': study.recommended_days,
                'finish_date': fields.Date.context_today(study),
            })
            study.activity_unlink(['mail.mail_activity_data_todo'])
        return True

    def action_approve(self, reason=None):
        self.env['fp.recipe.version']._assert_qa_manager()
        self._assert_state('done')
        reason = reason or self.env._("Shelf life approved by %s", self.env.user.name)
        for study in self:
            if study.formula_changed:
                raise UserError(self.env._(
                    "The formula of %s changed after the study started, so the results no longer apply to it. "
                    "Reject this study and start a new one.", study.version_id.display_name))
            if not 0 < study.approved_days <= study.validated_days:
                raise UserError(self.env._(
                    "The shelf life to approve must be from 1 to %s days, the longest time the tests support.",
                    study.validated_days))
            study._system(reason).write({
                'state': 'approved',
                'approved_by': self.env.user.id,
                'approved_date': fields.Datetime.now(),
                'approval_reason': reason,
            })
        self.version_id.filtered(lambda v: v.state == 'active')._apply_shelf_life_to_product()
        return True

    def action_reject(self, reason=None):
        """Close a running or finished study without a usable result."""
        self.env['fp.recipe.version']._assert_rnd_or_qa()
        self._assert_state('running', 'done')
        if not (reason or '').strip():
            raise UserError(self.env._("A reason is required to reject a shelf-life study."))
        self._system(reason).write({'state': 'rejected', 'reject_reason': reason})
        self.activity_unlink(['mail.mail_activity_data_todo'])
        return True

    @api.model
    def _cron_test_due_alerts(self):
        """Alert once for every test day that has come."""
        due = self.env['fp.shelf.life.test.day'].search([
            ('study_id.state', '=', 'running'), ('state', '=', 'pending'), ('alerted', '=', False),
            ('planned_date', '<=', fields.Date.context_today(self)),
        ]).filtered(lambda d: not d.study_id.has_failed)
        for study, test_days in due.grouped('study_id').items():
            self.env['fp.alert'].notify(
                'shelf_life_test_due', study, plant=study.plant_id,
                subject=self.env._("Shelf-life test due: %s", study.name),
                body=self.env._(
                    "%(product)s: test the samples of day %(days)s.", product=study.product_tmpl_id.display_name,
                    days=', '.join(str(day) for day in sorted(test_days.mapped('day')))),
            )
        due.with_context(**{SYSTEM_CONTEXT: True}).alerted = True
        return len(due)


class FpShelfLifePlanMixin(models.AbstractModel):
    """Part of a study plan: can only change while the study is a draft."""

    _name = 'fp.shelf.life.plan.mixin'
    _description = 'Shelf-Life Study Plan Line'

    study_id = fields.Many2one('fp.shelf.life.study', required=True, ondelete='cascade', index=True)

    def _check_plan_open(self):
        if self.env.context.get(SYSTEM_CONTEXT):
            return
        for study in self.study_id:
            if study.state != 'draft':
                raise UserError(self.env._(
                    "The plan of study %s cannot change after it has started. Duplicate the study instead.",
                    study.name))

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        records._check_plan_open()
        return records

    def write(self, vals):
        self._check_plan_open()
        res = super().write(vals)
        if 'study_id' in vals:
            self._check_plan_open()
        return res

    @api.ondelete(at_uninstall=False)
    def _unlink_plan_open(self):
        self._check_plan_open()


class FpShelfLifeCriterion(models.Model):
    """What is tested on every test day, and the limits it must stay in."""

    _name = 'fp.shelf.life.criterion'
    _inherit = ['fp.shelf.life.plan.mixin']
    _description = 'Shelf-Life Acceptance Criterion'
    _order = 'sequence, id'

    sequence = fields.Integer(default=10)
    from_template = fields.Boolean(readonly=True, help="Loaded from the QC template, so it cannot be edited here.")
    parameter_id = fields.Many2one('fp.qc.parameter', string='QC Parameter')
    name = fields.Char(string='Test', required=True)
    test_type = fields.Selection(TEST_TYPES, required=True, default='numeric')
    method = fields.Char(string='Test Method')
    unit = fields.Char()
    has_min = fields.Boolean(string='Lower Limit')
    min_value = fields.Float(string='Min', digits=(16, 4))
    has_max = fields.Boolean(string='Upper Limit', default=True)
    max_value = fields.Float(string='Max', digits=(16, 4))
    limit_display = fields.Char(string='Limits', compute='_compute_limit_display')

    @api.onchange('parameter_id')
    def _onchange_parameter_id(self):
        if self.parameter_id:
            self.name = self.parameter_id.name
            self.unit = self.parameter_id.uom_name
            self.test_type = self.parameter_id.shelf_life_test_type or 'numeric'

    @api.depends('test_type', 'has_min', 'min_value', 'has_max', 'max_value', 'unit')
    def _compute_limit_display(self):
        for criterion in self:
            if criterion.test_type != 'numeric':
                criterion.limit_display = False
                continue
            low = f"{criterion.min_value:g}" if criterion.has_min else '-'
            high = f"{criterion.max_value:g}" if criterion.has_max else '-'
            criterion.limit_display = f"{low} .. {high} {criterion.unit or ''}".strip()

    @api.constrains('test_type', 'has_min', 'min_value', 'has_max', 'max_value')
    def _check_limits(self):
        for criterion in self.filtered(lambda c: c.test_type == 'numeric'):
            if not (criterion.has_min or criterion.has_max):
                raise ValidationError(self.env._(
                    "'%s' is numeric: set a lower limit, an upper limit or both.", criterion.name))
            if criterion.has_min and criterion.has_max and criterion.min_value > criterion.max_value:
                raise ValidationError(self.env._("'%s': the minimum is greater than the maximum.", criterion.name))


class FpShelfLifeTestDay(models.Model):
    """A day on which samples are taken out of storage and tested."""

    _name = 'fp.shelf.life.test.day'
    _inherit = ['fp.shelf.life.plan.mixin']
    _description = 'Shelf-Life Test Day'
    _order = 'day, id'
    _rec_name = 'day'

    day = fields.Integer(required=True, help="Days after the start of the study.")
    planned_date = fields.Date(compute='_compute_planned_date', store=True)
    result_ids = fields.One2many('fp.shelf.life.result', 'test_day_id', string='Results', copy=False)
    skipped = fields.Boolean(readonly=True, copy=False)
    alerted = fields.Boolean(readonly=True, copy=False)
    state = fields.Selection(
        [('pending', 'Pending'), ('pass', 'Pass'), ('fail', 'Fail'), ('skipped', 'Not Tested')],
        string='Status', compute='_compute_state', store=True,
    )

    _day_uniq = models.Constraint('unique(study_id, day)', "Each test day can only be planned once.")
    _day_positive = models.Constraint('CHECK(day >= 0)', "A test day cannot be negative.")

    @api.depends('study_id.start_date', 'day')
    def _compute_planned_date(self):
        for test_day in self:
            start = test_day.study_id.start_date
            test_day.planned_date = start and start + timedelta(days=test_day.day)

    @api.depends('skipped', 'result_ids.state')
    def _compute_state(self):
        for test_day in self:
            states = set(test_day.result_ids.mapped('state'))
            if test_day.skipped:
                test_day.state = 'skipped'
            elif 'fail' in states:
                test_day.state = 'fail'
            elif not states or 'pending' in states:
                test_day.state = 'pending'
            else:
                test_day.state = 'pass'


class FpShelfLifeResult(models.Model):
    """Result of one criterion on one test day."""

    _name = 'fp.shelf.life.result'
    _description = 'Shelf-Life Test Result'
    _order = 'day, sequence, id'

    _RESULT_FIELDS = {'value', 'value_entered', 'verdict', 'observation'}

    test_day_id = fields.Many2one('fp.shelf.life.test.day', required=True, ondelete='cascade', index=True)
    criterion_id = fields.Many2one('fp.shelf.life.criterion', string='Test', required=True, ondelete='cascade')
    study_id = fields.Many2one(related='test_day_id.study_id', store=True, index=True)
    day = fields.Integer(related='test_day_id.day', store=True)
    planned_date = fields.Date(related='test_day_id.planned_date')
    sequence = fields.Integer(related='criterion_id.sequence', store=True)
    test_type = fields.Selection(related='criterion_id.test_type')
    limit_display = fields.Char(related='criterion_id.limit_display')
    value = fields.Float(string='Measured', digits=(16, 4), aggregator=None)
    value_entered = fields.Boolean(
        string='Entered', help="Ticked by itself when a value is typed. Tick it by hand when the measured value is 0.")
    verdict = fields.Selection(
        [('pass', 'Pass'), ('fail', 'Fail')], string='Pass / Fail', help="For tests that are judged by a person.")
    observation = fields.Char()
    tested_date = fields.Date(string='Tested On')
    tested_by = fields.Many2one('res.users')
    state = fields.Selection(
        [('pending', 'Pending'), ('pass', 'Pass'), ('fail', 'Fail'), ('skipped', 'Not Tested')],
        string='Result', compute='_compute_state', store=True,
    )

    @api.depends('test_day_id.skipped', 'value', 'value_entered', 'verdict', 'observation', 'criterion_id.test_type',
                 'criterion_id.has_min', 'criterion_id.min_value', 'criterion_id.has_max', 'criterion_id.max_value')
    def _compute_state(self):
        for result in self:
            criterion = result.criterion_id
            if criterion.test_type == 'numeric':
                if not result.value_entered:
                    result.state = 'pending'
                elif ((criterion.has_min and result.value < criterion.min_value)
                      or (criterion.has_max and result.value > criterion.max_value)):
                    result.state = 'fail'
                else:
                    result.state = 'pass'
            elif criterion.test_type == 'text' and not result.observation:
                result.state = 'pending'
            else:
                result.state = result.verdict or 'pending'
            if result.state == 'pending' and result.test_day_id.skipped:
                result.state = 'skipped'

    @api.onchange('value')
    def _onchange_value(self):
        if self.value:
            self.value_entered = True

    @api.constrains('tested_date', 'state')
    def _check_tested_date(self):
        today = fields.Date.context_today(self)
        for result in self.filtered(lambda r: r.state in ('pass', 'fail') and r.tested_date):
            if result.tested_date < result.planned_date:
                raise ValidationError(self.env._(
                    "Day %(day)s cannot be tested before %(date)s: the samples are not old enough.",
                    day=result.day, date=result.planned_date))
            if result.tested_date > today:
                raise ValidationError(self.env._("The test date of day %s is in the future.", result.day))

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.context.get(SYSTEM_CONTEXT):
            raise UserError(self.env._("Results are created when the study starts."))
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.context.get(SYSTEM_CONTEXT):
            if {'test_day_id', 'criterion_id'} & vals.keys():
                raise UserError(self.env._("A result cannot be moved to another test."))
            if self.filtered(lambda r: r.study_id.state != 'running'):
                raise UserError(self.env._("Results can only be recorded while the study is in progress."))
        vals = dict(vals)
        if 'value' in vals:
            vals.setdefault('value_entered', True)
        if not self._RESULT_FIELDS & vals.keys():
            return super().write(vals)
        vals.setdefault('tested_by', self.env.user.id)
        if 'tested_date' in vals:
            return super().write(vals)
        # keep a test date that was already there; the others are tested today
        dated = self.filtered('tested_date')
        super(FpShelfLifeResult, dated).write(vals)
        return super(FpShelfLifeResult, self - dated).write(
            {**vals, 'tested_date': fields.Date.context_today(self)})

    @api.ondelete(at_uninstall=False)
    def _unlink_never(self):
        if self.filtered(lambda r: r.study_id.state != 'draft'):
            raise UserError(self.env._("Shelf-life results cannot be deleted."))
