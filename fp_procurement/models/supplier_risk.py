from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

RISK_LEVELS = [('low', 'Low'), ('medium', 'Medium'), ('high', 'High')]
# Risk score (0-100) from which a supplier is rated Medium / High.
RISK_MEDIUM_FROM = 25.0
RISK_HIGH_FROM = 50.0


class SupplierQuestionnaire(models.Model):
    _name = 'supplier.questionnaire'
    _description = 'Supplier Risk Questionnaire'
    _order = 'name'

    name = fields.Char(string='Questionnaire', required=True, translate=True)
    description = fields.Text(string='Instructions for the Supplier')
    question_ids = fields.One2many(
        comodel_name='supplier.questionnaire.question',
        inverse_name='questionnaire_id',
        string='Questions',
        copy=True,
    )
    active = fields.Boolean(default=True)


class SupplierQuestionnaireQuestion(models.Model):
    _name = 'supplier.questionnaire.question'
    _description = 'Supplier Questionnaire Question'
    _order = 'sequence, id'

    questionnaire_id = fields.Many2one(
        comodel_name='supplier.questionnaire',
        string='Questionnaire',
        required=True,
        ondelete='cascade',
    )
    sequence = fields.Integer(default=10)
    name = fields.Char(string='Question', required=True, translate=True)
    answer_type = fields.Selection(
        selection=[('yes_no', 'Yes / No'), ('text', 'Free Text')],
        string='Answer Type',
        default='yes_no',
        required=True,
    )
    risk_answer = fields.Selection(
        selection=[('yes', 'Yes'), ('no', 'No')],
        string='Risky Answer',
        default='no',
        help='The answer that adds risk points. For "Do you hold a HACCP plan?" the risky answer is No.',
    )
    weight = fields.Integer(string='Risk Weight', default=1, help='Risk points added by a risky answer.')
    is_critical = fields.Boolean(
        string='Critical',
        help='A risky answer to a critical question rates the supplier High whatever the score.',
    )

    @api.constrains('weight')
    def _check_weight(self):
        for rec in self:
            if rec.weight < 0:
                raise ValidationError(_('The risk weight cannot be negative.'))


class SupplierRiskAssessment(models.Model):
    _name = 'supplier.risk.assessment'
    _description = 'Supplier Risk Assessment'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'fp.audit.mixin']
    _order = 'id desc'
    _fp_audit_fields = ('risk_level', 'override_level', 'override_reason')
    _fp_audit_state_field = 'state'

    name = fields.Char(
        string='Reference',
        required=True,
        copy=False,
        readonly=True,
        default=lambda self: _('New'),
    )
    partner_id = fields.Many2one(
        comodel_name='res.partner',
        string='Supplier',
        required=True,
        tracking=True,
        index=True,
    )
    questionnaire_id = fields.Many2one(
        comodel_name='supplier.questionnaire',
        string='Questionnaire',
        required=True,
        tracking=True,
    )
    assessment_date = fields.Date(string='Assessment Date', default=fields.Date.context_today)
    next_review_date = fields.Date(string='Next Review', tracking=True)
    assessor_id = fields.Many2one(
        comodel_name='res.users',
        string='Assessor',
        default=lambda self: self.env.user,
    )
    state = fields.Selection(
        selection=[
            ('draft', 'Draft'),
            ('sent', 'Sent to Supplier'),
            ('submitted', 'Answered'),
            ('done', 'Rated'),
            ('cancelled', 'Cancelled'),
        ],
        string='Status',
        default='draft',
        required=True,
        tracking=True,
        copy=False,
        index=True,
    )
    answer_ids = fields.One2many(
        comodel_name='supplier.risk.answer',
        inverse_name='assessment_id',
        string='Answers',
        copy=False,
    )
    risk_score = fields.Float(
        string='Risk Score',
        compute='_compute_risk',
        store=True,
        digits=(5, 1),
        help='Share of the possible risk points scored by risky answers, from 0 (no risk) to 100.',
    )
    critical_hit = fields.Boolean(string='Critical Answer', compute='_compute_risk', store=True)
    computed_level = fields.Selection(
        selection=RISK_LEVELS,
        string='Calculated Level',
        compute='_compute_risk',
        store=True,
    )
    override_level = fields.Selection(
        selection=RISK_LEVELS,
        string='Manual Level',
        tracking=True,
        help='A Gate Manager can replace the calculated level. A reason is mandatory.',
    )
    override_reason = fields.Text(string='Override Reason')
    risk_level = fields.Selection(
        selection=RISK_LEVELS,
        string='Risk Level',
        compute='_compute_risk_level',
        store=True,
        tracking=True,
    )
    notes = fields.Text(string='Assessor Notes')
    company_id = fields.Many2one(
        comodel_name='res.company',
        string='Company',
        required=True,
        default=lambda self: self.env.company,
    )

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', _('New')) == _('New'):
                vals['name'] = self.env['ir.sequence'].next_by_code('supplier.risk.assessment') or _('New')
        records = super().create(vals_list)
        for rec in records:
            if not rec.answer_ids:
                rec._load_questions()
        return records

    @api.onchange('questionnaire_id')
    def _onchange_questionnaire_id(self):
        """Pick a questionnaire on the form and its questions appear in the Answers lines at once."""
        if self.state != 'draft':
            return
        self.answer_ids = [(5, 0, 0)] + [
            (0, 0, {'question_id': q.id}) for q in self.questionnaire_id.question_ids
        ]

    def _load_questions(self):
        self.ensure_one()
        self.write({'answer_ids': [(5, 0, 0)] + [
            (0, 0, {'question_id': q.id}) for q in self.questionnaire_id.question_ids
        ]})

    @api.depends('answer_ids.risk_points', 'answer_ids.max_points', 'answer_ids.critical_risk')
    def _compute_risk(self):
        for rec in self:
            scored = rec.answer_ids.filtered(lambda a: a.answer_type == 'yes_no')
            total = sum(scored.mapped('max_points'))
            points = sum(scored.mapped('risk_points'))
            rec.risk_score = (points / total * 100.0) if total else 0.0
            rec.critical_hit = any(scored.mapped('critical_risk'))
            if rec.critical_hit or rec.risk_score >= RISK_HIGH_FROM:
                rec.computed_level = 'high'
            elif rec.risk_score >= RISK_MEDIUM_FROM:
                rec.computed_level = 'medium'
            else:
                rec.computed_level = 'low'

    @api.depends('computed_level', 'override_level')
    def _compute_risk_level(self):
        for rec in self:
            rec.risk_level = rec.override_level or rec.computed_level

    @api.constrains('override_level', 'override_reason')
    def _check_override(self):
        for rec in self:
            if rec.override_level and not rec.override_reason:
                raise ValidationError(_('Give a reason when the risk level is set manually.'))

    # ------------------------------------------------------------------
    # Workflow
    # ------------------------------------------------------------------
    def _check_manager(self):
        if not self.env.user.has_group('fp_procurement.group_gate_manager'):
            raise AccessError(_('Only a Gate Manager can rate a supplier.'))

    def action_load_questions(self):
        for rec in self:
            if rec.state != 'draft':
                raise UserError(_('Questions can only be reloaded while the assessment is in Draft.'))
            rec._load_questions()

    def action_send_to_portal(self):
        for rec in self:
            if rec.state != 'draft':
                raise UserError(_('Only Draft assessments can be sent to the supplier.'))
            if not rec.answer_ids:
                raise UserError(_('The questionnaire has no questions.'))
            rec.state = 'sent'
            rec.message_post(
                body=_('Questionnaire sent to %s. The supplier answers it from the supplier portal.')
                % rec.partner_id.display_name,
            )

    def action_submit(self):
        """Close the answering step: from the portal, or by the assessor for a phone or paper reply."""
        for rec in self:
            if rec.state not in ('draft', 'sent'):
                raise UserError(_('Only Draft or Sent assessments can be submitted.'))
            rec._check_all_answered()
            rec.state = 'submitted'

    def _check_all_answered(self):
        self.ensure_one()
        missing = self.answer_ids.filtered(lambda a: a.answer_type == 'yes_no' and not a.answer)
        if missing:
            raise UserError(
                _('Answer every Yes / No question first. Missing: %s')
                % ', '.join(missing.mapped('question_id.name'))
            )

    def action_confirm(self):
        self._check_manager()
        for rec in self:
            if rec.state not in ('draft', 'sent', 'submitted'):
                raise UserError(_('This assessment cannot be rated from its current status.'))
            rec._check_all_answered()
            rec.write({
                'state': 'done',
                'next_review_date': rec.next_review_date or self._default_next_review(rec.risk_level),
            })
            rec._update_partner()
            if rec.risk_level == 'high':
                self.env['fp.alert'].notify(
                    'supplier_high_risk', rec,
                    subject=_('High-risk supplier: %s') % rec.partner_id.display_name,
                    body=_('%(ref)s rated %(supplier)s High risk (score %(score).1f).') % {
                        'ref': rec.name, 'supplier': rec.partner_id.display_name, 'score': rec.risk_score,
                    },
                )

    def action_reset_draft(self):
        self._check_manager()
        for rec in self:
            was_done = rec.state == 'done'
            rec.state = 'draft'
            if was_done:
                rec._update_partner()

    def action_cancel(self):
        for rec in self:
            if rec.state == 'done':
                raise UserError(_('A rated assessment cannot be cancelled. Reset it to Draft first.'))
            rec.state = 'cancelled'

    @api.model
    def _default_next_review(self, level):
        months = {'high': 6, 'medium': 12}.get(level, 24)
        return fields.Date.context_today(self) + timedelta(days=30 * months)

    def _update_partner(self):
        for rec in self:
            rec.partner_id.sudo()._refresh_supplier_control()


class SupplierRiskAnswer(models.Model):
    _name = 'supplier.risk.answer'
    _description = 'Supplier Risk Answer'
    _order = 'sequence, id'

    assessment_id = fields.Many2one(
        comodel_name='supplier.risk.assessment',
        string='Assessment',
        required=True,
        ondelete='cascade',
        index=True,
    )
    question_id = fields.Many2one(
        comodel_name='supplier.questionnaire.question',
        string='Question',
        required=True,
        ondelete='restrict',
    )
    sequence = fields.Integer(related='question_id.sequence', store=True)
    answer_type = fields.Selection(related='question_id.answer_type', store=True)
    answer = fields.Selection(
        selection=[('yes', 'Yes'), ('no', 'No')],
        string='Answer',
    )
    text_answer = fields.Text(string='Comment')
    max_points = fields.Integer(compute='_compute_points', store=True)
    risk_points = fields.Integer(compute='_compute_points', store=True)
    critical_risk = fields.Boolean(compute='_compute_points', store=True)

    @api.depends('answer', 'question_id.weight', 'question_id.risk_answer', 'question_id.is_critical',
                 'question_id.answer_type')
    def _compute_points(self):
        for rec in self:
            question = rec.question_id
            if question.answer_type != 'yes_no':
                rec.max_points = rec.risk_points = 0
                rec.critical_risk = False
                continue
            risky = bool(rec.answer) and rec.answer == question.risk_answer
            rec.max_points = question.weight
            rec.risk_points = question.weight if risky else 0
            rec.critical_risk = risky and question.is_critical
