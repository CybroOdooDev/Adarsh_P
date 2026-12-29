# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import UserError

from .fp_audit_template import FINDING_SEVERITIES

NCR_SEVERITIES = ('major', 'critical')


class FpAudit(models.Model):
    """An internal, customer or regulatory audit: checklist, findings, and the NCR and CAPA that follow.
    Not to be confused with fp.audit.log, the history of field changes."""

    _name = 'fp.audit'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'fp.audit.scope.mixin', 'fp.audit.mixin']
    _description = 'Audit'
    _order = 'planned_date desc, id desc'
    _check_company_auto = True
    _fp_audit_fields = ('planned_date', 'lead_auditor_id', 'result')
    _fp_audit_state_field = 'state'

    name = fields.Char(string='Reference', required=True, copy=False, readonly=True, default='New')
    state = fields.Selection(
        [('planned', 'Planned'), ('in_progress', 'In progress'), ('completed', 'Follow-up'),
         ('closed', 'Closed'), ('cancelled', 'Cancelled')],
        string='Status', default='planned', required=True, readonly=True, copy=False, tracking=True, index=True)
    programme_id = fields.Many2one(
        'fp.audit.programme', string='Programme', readonly=True, copy=False, index='btree_not_null', ondelete='set null')
    external_auditor = fields.Char(help="Name of the customer's auditor or of the inspector.")
    planned_date = fields.Date(required=True, tracking=True, index=True, default=fields.Date.context_today)
    completion_date = fields.Date(string='Completed on', readonly=True, copy=False)
    closed_date = fields.Date(string='Closed on', readonly=True, copy=False)
    closed_by_id = fields.Many2one('res.users', string='Closed by', readonly=True, copy=False)
    line_ids = fields.One2many('fp.audit.line', 'audit_id', string='Checklist Answers')
    finding_ids = fields.One2many('fp.audit.finding', 'audit_id', string='Findings')
    score = fields.Float(
        string='Score (%)', compute='_compute_score', store=True, digits=(5, 1),
        help="Conforming answers as a share of the applicable questions.")
    result = fields.Selection(
        [('pass', 'Pass'), ('conditional', 'Conditional pass'), ('fail', 'Fail')], copy=False, tracking=True,
        compute='_compute_result', store=True, readonly=False,
        help="Filled in from the answers: Pass when all are conforming, Fail when all are non-conforming or all are "
             "not applicable, Conditional pass when they are mixed. It is chosen by hand only when the audit has "
             "no checklist.")
    summary = fields.Text(copy=False)
    is_overdue = fields.Boolean(compute='_compute_is_overdue', search='_search_is_overdue')
    finding_count = fields.Integer(compute='_compute_finding_counts')
    open_finding_count = fields.Integer(compute='_compute_finding_counts')
    ncr_count = fields.Integer(compute='_compute_finding_counts')
    capa_count = fields.Integer(compute='_compute_finding_counts')

    @api.depends('line_ids.answer')
    def _compute_score(self):
        for audit in self:
            answers = audit.line_ids.mapped('answer')
            conforming = answers.count('conform')
            applicable = conforming + answers.count('nonconform')
            audit.score = 100.0 * conforming / applicable if applicable else 0.0

    @api.depends('planned_date', 'state')
    def _compute_is_overdue(self):
        today = fields.Date.context_today(self)
        for audit in self:
            audit.is_overdue = bool(
                audit.state in ('planned', 'in_progress') and audit.planned_date and audit.planned_date < today)

    def _search_is_overdue(self, operator, value):
        if operator != 'in':
            return NotImplemented
        domain = [('planned_date', '<', fields.Date.context_today(self)), ('state', 'in', ('planned', 'in_progress'))]
        return domain if True in value else ['!', '&'] + domain

    @api.depends('finding_ids.state', 'finding_ids.ncr_id', 'finding_ids.capa_id')
    def _compute_finding_counts(self):
        for audit in self:
            findings = audit.sudo().finding_ids
            audit.finding_count = len(findings)
            audit.open_finding_count = len(findings.filtered(lambda finding: finding.state == 'open'))
            audit.ncr_count = len(findings.ncr_id)
            audit.capa_count = len(findings._fp_capas())

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', 'New') == 'New':
                vals['name'] = self.env['ir.sequence'].next_by_code('fp.audit') or 'New'
        audits = super().create(vals_list)
        audits.filtered(lambda audit: audit.state == 'planned')._fp_load_checklist()
        return audits

    @api.onchange('template_id')
    def _onchange_template_id(self):
        """Show the questions as soon as a checklist is chosen, so that the audit can be prepared."""
        if self.state == 'planned':
            self.line_ids = [(5, 0, 0)]
            self._fp_load_checklist()

    def _fp_suggested_result(self):
        """Result that follows from the answers. False while a question is unanswered.

        All conforming is a Pass, all non-conforming or all not applicable a Fail, and any mix a Conditional pass.
        """
        self.ensure_one()
        answers = set(self.line_ids.mapped('answer'))
        severities = set(self.finding_ids.mapped('severity'))
        if False in answers:
            return False
        if answers in ({'na'}, {'nonconform'}):
            return 'fail'
        if len(answers) > 1:
            return 'conditional'
        # all conforming, or no checklist: only the findings recorded by hand can lower the result
        if not answers and 'critical' in severities:
            return 'fail'
        if severities - {'observation'}:
            return 'conditional'
        return 'pass' if answers or severities else False

    @api.depends('state', 'line_ids.answer', 'finding_ids.severity')
    def _compute_result(self):
        """Follow the answers while the audit is in progress. Without a checklist the result is chosen by hand."""
        for audit in self:
            if audit.state == 'in_progress' and audit.line_ids:
                audit.result = audit._fp_suggested_result()
            else:
                audit.result = audit.result

    def _fp_load_checklist(self):
        """Copy the questions of the checklist into the audits that have none yet."""
        for audit in self.filtered(lambda audit: audit.template_id and not audit.line_ids):
            audit.line_ids = [(0, 0, line._to_audit_line_values()) for line in audit.template_id.line_ids]

    def write(self, vals):
        locked = {'audit_type', 'partner_id', 'authority', 'plant_id', 'area_id', 'template_id', 'planned_date',
                  'result', 'company_id'}
        if locked & set(vals) and any(audit.state in ('completed', 'closed') for audit in self):
            raise UserError(self.env._("A completed audit cannot be changed."))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_started(self):
        if any(audit.state not in ('planned', 'cancelled') for audit in self):
            raise UserError(self.env._("Only a planned or cancelled audit can be deleted."))

    def _fp_check_open(self):
        """The checklist and the findings are fixed once the audit is completed."""
        if any(audit.state not in ('planned', 'in_progress') for audit in self):
            raise UserError(self.env._("The checklist and findings of a completed or cancelled audit cannot be changed."))

    # ------------------------------------------------------------------
    # Workflow
    # ------------------------------------------------------------------
    def action_start(self):
        """Start the audit, with the questions of its checklist."""
        for audit in self:
            if audit.state != 'planned':
                raise UserError(self.env._("Only a planned audit can be started."))
            audit._fp_load_checklist()
            audit.state = 'in_progress'
        return True

    def action_create_findings(self):
        """Record a finding for each non-conforming answer that has none yet."""
        for audit in self:
            if audit.state != 'in_progress':
                raise UserError(self.env._("Findings are recorded while the audit is in progress."))
            failed = audit.line_ids.filtered(lambda line: line.answer == 'nonconform')
            missing = failed.filtered(lambda line: not line.evidence)
            if missing:
                raise UserError(self.env._(
                    "Enter the evidence of the non-conforming answers first:\n%s", '\n'.join(missing.mapped('name'))))
            self.env['fp.audit.finding'].create([{
                'audit_id': audit.id, 'line_id': line.id, 'clause': line.clause, 'severity': line.severity,
                'name': line.name, 'description': line.evidence,
            } for line in failed - audit.finding_ids.line_id])
        return True

    def action_complete(self):
        """End the audit: every question is answered, and major and critical findings open their NCR and CAPA."""
        for audit in self:
            if audit.state != 'in_progress':
                raise UserError(self.env._("Only an audit in progress can be completed."))
            if audit.line_ids.filtered(lambda line: not line.answer):
                raise UserError(self.env._("Answer every question of the checklist before completing the audit."))
            suggested = audit._fp_suggested_result()
            audit.result = suggested if audit.line_ids else audit.result or suggested
            if not audit.result:
                raise UserError(self.env._("Select the audit result before completing the audit."))
            audit.action_create_findings()
            audit.finding_ids._fp_raise_follow_up()
            audit.write({'state': 'completed', 'completion_date': fields.Date.context_today(audit)})
            if audit.result == 'fail':
                self.env['fp.alert'].notify('audit_failed', audit, plant=audit.plant_id or None)
        return True

    def action_close(self):
        """Close the audit once every finding is closed (QA Manager)."""
        if not (self.env.su or self.env.user.has_group('fp_base.group_fp_qa_manager')):
            raise UserError(self.env._("Only a QA Manager can close an audit."))
        for audit in self:
            if audit.state != 'completed':
                raise UserError(self.env._("Only a completed audit can be closed."))
            pending = audit.finding_ids.filtered(lambda finding: finding.state == 'open')
            if pending:
                raise UserError(self.env._(
                    "Close these findings, with their NCR and CAPA, first:\n%s", '\n'.join(pending.mapped('name'))))
            audit.write({
                'state': 'closed', 'closed_by_id': self.env.user.id, 'closed_date': fields.Date.context_today(audit)})
        return True

    def action_cancel(self):
        if any(audit.state not in ('planned', 'in_progress') for audit in self):
            raise UserError(self.env._("A completed audit cannot be cancelled."))
        self.write({'state': 'cancelled'})
        return True

    def action_view_findings(self):
        self.ensure_one()
        action = self.env['ir.actions.actions']._for_xml_id('fp_base.fp_audit_finding_action')
        action.update(domain=[('audit_id', '=', self.id)], context={})
        return action

    def action_view_ncr(self):
        self.ensure_one()
        action = self.env['ir.actions.actions']._for_xml_id('fp_base.fp_ncr_action')
        action.update(domain=[('id', 'in', self.finding_ids.ncr_id.ids)], context={'create': False})
        return action

    def action_view_capa(self):
        self.ensure_one()
        action = self.env['ir.actions.actions']._for_xml_id('fp_base.action_fp_capa')
        action.update(domain=[('id', 'in', self.finding_ids._fp_capas().ids)], context={'create': False})
        return action

    @api.model
    def _cron_fp_overdue_alerts(self):
        """Alert the day after the planned date, then every week until the audit is completed."""
        today = fields.Date.context_today(self)
        for audit in self.search([('is_overdue', '=', True)]):
            days = (today - audit.planned_date).days
            if days == 1 or days % 7 == 0:
                self.env['fp.alert'].notify(
                    'audit_overdue', audit, plant=audit.plant_id or None,
                    body=self.env._("%(audit)s was planned for %(date)s and is not completed.",
                                    audit=audit.name, date=audit.planned_date))


class FpAuditLine(models.Model):
    _name = 'fp.audit.line'
    _description = 'Audit Checklist Answer'
    _order = 'sequence, id'

    audit_id = fields.Many2one('fp.audit', required=True, index=True, ondelete='cascade')
    sequence = fields.Integer(default=10)
    clause = fields.Char()
    name = fields.Char(string='Question', required=True)
    severity = fields.Selection(FINDING_SEVERITIES, string='Severity if failed', default='minor', required=True)
    answer = fields.Selection([('conform', 'Conforming'), ('nonconform', 'Non-conforming'), ('na', 'Not applicable')])
    evidence = fields.Text(help="What was seen. Required for a non-conforming answer.")

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        lines.audit_id._fp_check_open()
        return lines

    def write(self, vals):
        self.audit_id._fp_check_open()
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_completed(self):
        self.audit_id._fp_check_open()


class FpAuditFinding(models.Model):
    _name = 'fp.audit.finding'
    _inherit = ['mail.thread', 'fp.audit.mixin']
    _description = 'Audit Finding'
    _order = 'audit_id desc, id'
    _fp_audit_fields = ('severity', 'correction', 'resolved')

    audit_id = fields.Many2one('fp.audit', required=True, index=True, ondelete='cascade')
    line_id = fields.Many2one('fp.audit.line', string='Checklist question', readonly=True, ondelete='set null')
    audit_type = fields.Selection(related='audit_id.audit_type', store=True)
    audit_state = fields.Selection(related='audit_id.state', string='Audit status')
    company_id = fields.Many2one(related='audit_id.company_id', store=True, index=True)
    plant_id = fields.Many2one(related='audit_id.plant_id', store=True, index='btree_not_null')
    clause = fields.Char()
    name = fields.Char(string='Finding', required=True)
    description = fields.Text(string='Evidence')
    severity = fields.Selection(
        FINDING_SEVERITIES, default='minor', required=True, tracking=True,
        help="A major or critical finding opens an NCR and a CAPA when the audit is completed, as set on the "
             "hold reason Audit finding.")
    responsible_id = fields.Many2one('res.users', string='Responsible', tracking=True)
    due_date = fields.Date(tracking=True)
    correction = fields.Text(help="What was done about it.")
    resolved = fields.Boolean(readonly=True, copy=False)
    ncr_id = fields.Many2one('fp.ncr', string='NCR', readonly=True, copy=False, index='btree_not_null', ondelete='restrict')
    capa_id = fields.Many2one('fp.capa', string='CAPA', readonly=True, copy=False, index='btree_not_null', ondelete='set null')
    state = fields.Selection([('open', 'Open'), ('closed', 'Closed')], compute='_compute_state', store=True)

    can_create_capa = fields.Boolean(compute='_compute_can_create_capa')

    @api.model
    def _fp_follow_up_settings(self):
        """(creates an NCR, creates a CAPA), as set on the hold reason Audit finding."""
        reason = self.env['fp.hold.reason'].sudo().search([('code', '=', 'audit_finding')], limit=1)
        return (reason.creates_ncr, reason.creates_capa) if reason else (True, True)

    @api.depends('severity', 'state', 'audit_id.state', 'capa_id', 'ncr_id.capa_ids')
    def _compute_can_create_capa(self):
        """No button when CAPAs are created automatically, except for a major or critical finding that was
        completed while that was switched off and so has none."""
        automatic = self._fp_follow_up_settings()[1]
        for finding in self:
            finding.can_create_capa = (
                finding.audit_id.state == 'completed' and finding.state == 'open' and not finding.sudo()._fp_capas()
                and (not automatic or finding.severity in NCR_SEVERITIES))

    def _fp_capas(self):
        return self.capa_id | self.ncr_id.capa_ids

    @api.depends('resolved', 'capa_id.state', 'ncr_id.state', 'ncr_id.capa_ids.state')
    def _compute_state(self):
        """A finding with an NCR closes with it; the others are resolved by hand. Its CAPAs must be done too."""
        for finding in self:
            done = finding.ncr_id.state == 'closed' if finding.ncr_id else finding.resolved
            pending = finding._fp_capas().filtered(lambda capa: capa.state not in ('closed', 'cancel'))
            finding.state = 'closed' if done and not pending else 'open'

    @api.model_create_multi
    def create(self, vals_list):
        findings = super().create(vals_list)
        findings.audit_id._fp_check_open()
        return findings

    def write(self, vals):
        if {'audit_id', 'line_id', 'clause', 'name', 'description', 'severity'} & set(vals):
            self.audit_id._fp_check_open()
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_completed(self):
        self.audit_id._fp_check_open()

    def _fp_raise_follow_up(self):
        """Open the NCR and the CAPA of each major or critical finding, as set on the hold reason Audit finding.
        No hold is raised: an audit has no lot to block. The auditor may not create these by hand, hence sudo."""
        creates_ncr, creates_capa = self._fp_follow_up_settings()
        if not creates_ncr:
            return
        for finding in self.filtered(lambda f: f.severity in NCR_SEVERITIES and not f.ncr_id):
            audit = finding.audit_id
            finding.ncr_id = self.env['fp.ncr'].sudo().create({
                'description': '%s: %s\n%s' % (audit.name, finding.name, finding.description or ''),
                'source': 'fp_base', 'source_model': audit._name, 'source_res_id': audit.id,
                'severity': finding.severity, 'plant_id': audit.plant_id.id, 'company_id': audit.company_id.id,
            })
            if creates_capa:
                finding.sudo()._fp_create_capa()

    def _fp_create_capa(self):
        self.ensure_one()
        audit = self.audit_id
        self.capa_id = self.env['fp.capa'].create({
            'title': self.name, 'source': 'audit', 'ncr_id': self.ncr_id.id, 'partner_id': audit.partner_id.id,
            'description': '%s: %s\n%s' % (audit.name, self.name, self.description or ''),
            'responsible_id': (self.responsible_id or audit.lead_auditor_id or self.env.user).id,
            'due_date': self.due_date, 'company_id': self.company_id.id,
        })

    def action_create_capa(self):
        """Raise the CAPA of the finding, linked to its NCR when it has one."""
        self.ensure_one()
        if self.audit_state != 'completed':
            raise UserError(self.env._("Complete the audit before raising a CAPA."))
        if self.state == 'closed':
            raise UserError(self.env._("This finding is already closed."))
        if not self._fp_capas():
            self._fp_create_capa()
        return {
            'type': 'ir.actions.act_window', 'res_model': 'fp.capa', 'res_id': self._fp_capas()[:1].id,
            'view_mode': 'form'}

    def action_resolve(self):
        """Close a finding that has no NCR, once its correction is recorded."""
        for finding in self:
            if finding.audit_state != 'completed':
                raise UserError(self.env._("Findings are resolved after the audit is completed."))
            if finding.ncr_id:
                raise UserError(self.env._("This finding closes with NCR %s.", finding.ncr_id.name))
            if not finding.correction:
                raise UserError(self.env._("Enter what was done about the finding first."))
            if finding._fp_capas().filtered(lambda capa: capa.state not in ('closed', 'cancel')):
                raise UserError(self.env._("Close the CAPA of this finding first."))
        self.write({'resolved': True})
        return True
