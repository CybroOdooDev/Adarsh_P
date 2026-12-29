from dateutil.relativedelta import relativedelta

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

# Months between two audits, by supplier risk level (overridable in system parameters:
# fp_procurement.audit_months_high / _medium / _low).
AUDIT_MONTHS = {'high': 6, 'medium': 12, 'low': 24}
# A new audit is scheduled this many days before it falls due.
AUDIT_LEAD_DAYS = 30


class SupplierAudit(models.Model):
    _name = 'supplier.audit'
    _description = 'Supplier Audit'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'fp.audit.mixin']
    _order = 'planned_date desc, id desc'
    _fp_audit_fields = ('planned_date', 'auditor_id', 'result', 'score')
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
    audit_type = fields.Selection(
        selection=[
            ('initial', 'Initial Qualification'),
            ('surveillance', 'Surveillance'),
            ('recertification', 'Re-certification'),
            ('for_cause', 'For Cause'),
        ],
        string='Audit Type',
        default='surveillance',
        required=True,
        tracking=True,
    )
    planned_date = fields.Date(string='Planned Date', required=True, tracking=True)
    auditor_id = fields.Many2one(
        comodel_name='res.users',
        string='Auditor',
        tracking=True,
    )
    scope = fields.Text(string='Scope')
    state = fields.Selection(
        selection=[
            ('planned', 'Planned'),
            ('in_progress', 'In Progress'),
            ('done', 'Completed'),
            ('cancelled', 'Cancelled'),
        ],
        string='Status',
        default='planned',
        required=True,
        tracking=True,
        copy=False,
        index=True,
    )
    completion_date = fields.Date(string='Completed On', readonly=True, copy=False)
    score = fields.Float(string='Audit Score (0-100)', digits=(5, 1), tracking=True)
    result = fields.Selection(
        selection=[
            ('pass', 'Pass'),
            ('conditional', 'Conditional Pass'),
            ('fail', 'Fail'),
        ],
        string='Result',
        tracking=True,
    )
    summary = fields.Text(string='Audit Summary')
    next_audit_date = fields.Date(string='Next Audit Due', readonly=True, copy=False)
    is_overdue = fields.Boolean(string='Overdue', compute='_compute_is_overdue')
    finding_ids = fields.One2many(
        comodel_name='supplier.audit.finding',
        inverse_name='audit_id',
        string='Findings',
    )
    finding_count = fields.Integer(compute='_compute_finding_counts')
    open_scar_count = fields.Integer(compute='_compute_finding_counts')
    portal_visible = fields.Boolean(
        string='Share with Supplier',
        help='The supplier sees the audit and answers its corrective action requests in the supplier portal.',
    )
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
                vals['name'] = self.env['ir.sequence'].next_by_code('supplier.audit') or _('New')
        return super().create(vals_list)

    @api.constrains('score')
    def _check_score(self):
        for rec in self:
            if not 0.0 <= rec.score <= 100.0:
                raise ValidationError(_('The audit score must be between 0 and 100.'))

    @api.depends('planned_date', 'state')
    def _compute_is_overdue(self):
        today = fields.Date.context_today(self)
        for rec in self:
            rec.is_overdue = bool(rec.state in ('planned', 'in_progress') and rec.planned_date and rec.planned_date < today)

    @api.depends('finding_ids', 'finding_ids.scar_state')
    def _compute_finding_counts(self):
        for rec in self:
            rec.finding_count = len(rec.finding_ids)
            rec.open_scar_count = len(rec.finding_ids.filtered(lambda f: f.scar_state in ('open', 'submitted')))

    # ------------------------------------------------------------------
    # Workflow
    # ------------------------------------------------------------------
    def action_start(self):
        for rec in self:
            if rec.state != 'planned':
                raise UserError(_('Only Planned audits can be started.'))
            rec.state = 'in_progress'

    def action_complete(self):
        if not self.env.user.has_group('fp_procurement.group_gate_manager'):
            raise AccessError(_('Only a Gate Manager can complete an audit.'))
        for rec in self:
            if rec.state not in ('planned', 'in_progress'):
                raise UserError(_('Only Planned or In Progress audits can be completed.'))
            if not rec.result:
                raise UserError(_('Select the audit result before completing the audit.'))
            today = fields.Date.context_today(rec)
            rec.write({
                'state': 'done',
                'completion_date': today,
                'next_audit_date': rec._next_due_date(today),
            })
            rec._raise_ncrs()
            rec.partner_id.sudo()._refresh_supplier_control()
            if rec.result == 'fail':
                self.env['fp.alert'].notify(
                    'supplier_audit_failed', rec,
                    subject=_('Supplier audit failed: %s') % rec.partner_id.display_name,
                    body=_('Audit %(ref)s of %(supplier)s failed (score %(score).1f).') % {
                        'ref': rec.name, 'supplier': rec.partner_id.display_name, 'score': rec.score,
                    },
                )

    def action_cancel(self):
        for rec in self:
            if rec.state == 'done':
                raise UserError(_('A completed audit cannot be cancelled.'))
            rec.state = 'cancelled'

    def action_reset_planned(self):
        for rec in self:
            if rec.state == 'cancelled':
                rec.state = 'planned'

    def _next_due_date(self, from_date):
        self.ensure_one()
        level = self.partner_id.supplier_risk_level or 'low'
        param = self.env['ir.config_parameter'].sudo().get_param('fp_procurement.audit_months_%s' % level)
        try:
            months = int(param) if param else AUDIT_MONTHS[level]
        except ValueError:
            months = AUDIT_MONTHS[level]
        if self.result == 'fail':
            months = min(months, 3)  # re-audit a failed supplier quickly
        return from_date + relativedelta(months=months)

    def _raise_ncrs(self):
        """Open one NCR (fp_base) for each major or critical finding that has none."""
        for rec in self:
            for finding in rec.finding_ids.filtered(lambda f: f.severity in ('major', 'critical') and not f.ncr_id):
                finding.ncr_id = self.env['fp.ncr'].sudo().create({
                    'description': _('Supplier audit %(ref)s, %(supplier)s: %(finding)s') % {
                        'ref': rec.name,
                        'supplier': rec.partner_id.display_name,
                        'finding': finding.name,
                    },
                    'source': 'fp_procurement',
                    'source_model': rec._name,
                    'source_res_id': rec.id,
                    'severity': 'critical' if finding.severity == 'critical' else 'major',
                    'company_id': rec.company_id.id,
                })

    # ------------------------------------------------------------------
    # Scheduler
    # ------------------------------------------------------------------
    @api.model
    def _cron_schedule_audits(self):
        """Daily: plan the next audit of each approved supplier before it falls due."""
        today = fields.Date.context_today(self)
        horizon = today + relativedelta(days=AUDIT_LEAD_DAYS)
        approvals = self.env['vendor.approval'].sudo().search([
            ('state', '=', 'approved'),
            ('valid_until', '>=', today),
        ])
        alerts = self.env['fp.alert']
        for partner in approvals.mapped('partner_id'):
            open_audit = self.sudo().search_count([
                ('partner_id', '=', partner.id),
                ('state', 'in', ('planned', 'in_progress')),
            ])
            if open_audit:
                continue
            last = self.sudo().search([
                ('partner_id', '=', partner.id),
                ('state', '=', 'done'),
            ], order='completion_date desc, id desc', limit=1)
            if last:
                due = last.next_audit_date or last._next_due_date(last.completion_date)
                audit_type = 'surveillance'
            else:
                due = today
                audit_type = 'initial'
            if due > horizon:
                continue
            audit = self.sudo().create({
                'partner_id': partner.id,
                'audit_type': audit_type,
                'planned_date': max(due, today),
                'scope': _('Scheduled automatically (risk level: %s).') % (partner.supplier_risk_level or _('not rated')),
            })
            alerts.notify(
                'supplier_audit_due', audit,
                subject=_('Supplier audit scheduled: %s') % partner.display_name,
                body=_('%(ref)s is planned for %(date)s. Assign an auditor.') % {
                    'ref': audit.name, 'date': audit.planned_date,
                },
            )
        return True


class SupplierAuditFinding(models.Model):
    _name = 'supplier.audit.finding'
    _description = 'Supplier Audit Finding'
    _order = 'audit_id, id'

    audit_id = fields.Many2one(
        comodel_name='supplier.audit',
        string='Audit',
        required=True,
        ondelete='cascade',
        index=True,
    )
    partner_id = fields.Many2one(related='audit_id.partner_id', store=True, string='Supplier')
    name = fields.Char(string='Finding', required=True)
    severity = fields.Selection(
        selection=[
            ('observation', 'Observation'),
            ('minor', 'Minor'),
            ('major', 'Major'),
            ('critical', 'Critical'),
        ],
        string='Severity',
        default='minor',
        required=True,
    )
    requires_scar = fields.Boolean(
        string='SCAR Required',
        compute='_compute_requires_scar',
        store=True,
        readonly=False,
        help='Supplier Corrective Action Request. Required by default for minor, major and critical findings.',
    )
    scar_due_date = fields.Date(string='SCAR Due')
    scar_state = fields.Selection(
        selection=[
            ('none', 'Not Required'),
            ('open', 'Open'),
            ('submitted', 'Response Received'),
            ('closed', 'Closed'),
        ],
        string='SCAR Status',
        compute='_compute_scar_state',
        store=True,
        readonly=False,
    )
    scar_response = fields.Text(string='Supplier Response')
    scar_closed_date = fields.Date(string='SCAR Closed On', readonly=True)
    ncr_id = fields.Many2one('fp.ncr', string='NCR', readonly=True, copy=False, ondelete='set null')

    @api.depends('severity')
    def _compute_requires_scar(self):
        for rec in self:
            rec.requires_scar = rec.severity != 'observation'

    @api.depends('requires_scar')
    def _compute_scar_state(self):
        for rec in self:
            if not rec.requires_scar:
                rec.scar_state = 'none'
            elif rec.scar_state in (False, 'none'):
                rec.scar_state = 'open'

    def action_close_scar(self):
        if not self.env.user.has_group('fp_procurement.group_gate_manager'):
            raise AccessError(_('Only a Gate Manager can verify and close a SCAR.'))
        for rec in self:
            if rec.scar_state != 'submitted':
                raise UserError(_('The supplier has not answered this SCAR yet.'))
            rec.write({'scar_state': 'closed', 'scar_closed_date': fields.Date.context_today(rec)})
            rec.audit_id.message_post(body=_('SCAR closed for finding: %s') % rec.name)

    def action_reopen_scar(self):
        for rec in self.filtered(lambda f: f.scar_state in ('submitted', 'closed')):
            rec.write({'scar_state': 'open', 'scar_closed_date': False})
