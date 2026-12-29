# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

from odoo import Command, api, fields, models
from odoo.exceptions import UserError

from .fp_em_limit import REFERENCE_STANDARDS, _is_qa_manager, _is_qc_analyst


class FpEmSample(models.Model):
    _name = 'fp.em.sample'
    _description = 'Environmental Monitoring Sample'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'fp.audit.mixin']
    _order = 'planned_date desc, id desc'
    _fp_audit_state_field = 'state'

    name = fields.Char('Reference', default='New', readonly=True, copy=False)
    check_type = fields.Selection([('environmental', 'Environmental')], default='environmental', readonly=True)
    site_id = fields.Many2one('fp.em.site', string='Sampling Point', required=True, tracking=True)
    zone = fields.Selection(related='site_id.zone', store=True)
    line_id = fields.Many2one(related='site_id.line_id', string='Area', store=True)
    sample_type = fields.Selection(related='site_id.sample_type', store=True)
    plant_id = fields.Many2one(related='site_id.plant_id', store=True)
    planned_date = fields.Date(required=True, default=fields.Date.context_today, tracking=True)
    sampled_date = fields.Date(readonly=True, copy=False)
    sampled_at = fields.Datetime('Sampling Date and Time', copy=False)
    done_date = fields.Date(readonly=True, copy=False)
    responsible_id = fields.Many2one('res.users', string='Sampled By', default=lambda s: s.env.user)
    shift = fields.Selection([('morning', 'Morning'), ('afternoon', 'Afternoon'), ('night', 'Night')])
    production_status = fields.Selection([
        ('running', 'Running'), ('idle', 'Idle'), ('after_cleaning', 'After Cleaning'),
        ('before_startup', 'Before Start-up'),
    ])
    sample_label = fields.Char('Sample ID / Label', copy=False, help="Printed on the sample.")
    lab_type = fields.Selection([('internal', 'In-house'), ('external', 'External')], default='internal')
    lab_name = fields.Char('Lab Name')
    date_sent = fields.Datetime('Date Sent')
    date_received = fields.Datetime('Date Received')
    result_due = fields.Datetime(
        'Results Due', compute='_compute_result_due', store=True,
        help="When the last incubating test of this sample can be read.")
    analyst_id = fields.Many2one('res.users', string='Analyst', readonly=True, copy=False)
    verified_by_id = fields.Many2one('res.users', string='Verified By', readonly=True, copy=False)
    verified_date = fields.Datetime('Approval Date', readonly=True, copy=False)
    state = fields.Selection([
        ('planned', 'Draft'), ('in_lab', 'Sampled / In Lab'),
        ('result', 'Result Entered'), ('verified', 'Verified'), ('done', 'Done'), ('cancel', 'Cancelled'),
    ], default='planned', tracking=True, copy=False, group_expand='_group_expand_states')
    line_ids = fields.One2many('fp.em.sample.line', 'sample_id', string='Results', copy=True)
    result = fields.Selection([
        ('pass', 'Pass'), ('alert', 'Alert'), ('action', 'Fail (Action Limit)'),
    ], compute='_compute_result', store=True, tracking=True)
    is_overdue = fields.Boolean(compute='_compute_is_overdue', search='_search_is_overdue')
    overdue_alerted = fields.Boolean(copy=False)
    area_hold = fields.Boolean(related='site_id.area_hold')
    ncr_id = fields.Many2one('fp.ncr', string='NCR', copy=False, readonly=True)
    hold_reason_id = fields.Many2one(
        'fp.hold.reason', string='Hold reason', copy=False, tracking=True,
        default=lambda self: self.env['fp.hold.reason'].search([('code', '=', 'em_over_limit')], limit=1),
        help="Set in Configuration > Hold Reasons (code em_over_limit): it decides whether an alert or fail "
             "opens an NCR and a CAPA. A critical fail (Zone 1 or pathogen) also opens a hold with this reason.")
    hold_id = fields.Many2one('fp.hold', string='Hold', copy=False, readonly=True, ondelete='set null')
    hold_state = fields.Selection(related='hold_id.state', string='Hold status')
    capa_ids = fields.One2many('fp.capa', 'em_sample_id', string='CAPA')
    capa_count = fields.Integer(compute='_compute_capa_count')
    root_ncr_id = fields.Many2one('fp.ncr', string='Investigation NCR', compute='_compute_capa_count')
    retest_of_id = fields.Many2one('fp.em.sample', string='Re-test Of', copy=False, readonly=True)
    retest_ids = fields.One2many('fp.em.sample', 'retest_of_id', string='Re-tests')
    retest_count = fields.Integer(compute='_compute_retest_count')
    reopen_locked = fields.Boolean(
        compute='_compute_reopen_locked', recursive=True,
        help="A re-test of this sample's chain has passed and the investigation is closed: nothing in the chain can be reopened.")
    note = fields.Text()
    company_id = fields.Many2one('res.company', default=lambda s: s.env.company)

    @api.model
    def _group_expand_states(self, states, domain):
        """Show every sample stage as a kanban column, even the empty ones."""
        return ['planned', 'in_lab', 'result', 'verified', 'done']

    @api.depends('line_ids.state')
    def _compute_result(self):
        """Overall result: the worst result of the lines (action, alert or pass)."""
        for sample in self:
            states = set(sample.line_ids.mapped('state'))
            if 'action' in states:
                sample.result = 'action'
            elif 'alert' in states:
                sample.result = 'alert'
            elif states == {'pass'}:
                sample.result = 'pass'
            else:
                sample.result = False

    @api.depends('line_ids.incubation_due')
    def _compute_result_due(self):
        """The latest due time of the tests that need incubation."""
        for sample in self:
            dues = [due for due in sample.line_ids.mapped('incubation_due') if due]
            sample.result_due = max(dues) if dues else False

    @api.depends('planned_date', 'state')
    def _compute_is_overdue(self):
        """Flag samples past their planned date that are not yet resulted."""
        today = fields.Date.context_today(self)
        for sample in self:
            sample.is_overdue = bool(
                sample.planned_date and sample.planned_date < today
                and sample.state in ('planned', 'in_lab'))

    def _search_is_overdue(self, operator, value):
        """Search samples by the overdue flag."""
        today = fields.Date.context_today(self)
        positive = (operator == '=' and value) or (operator == '!=' and not value) \
            or (operator == 'in' and True in value) or (operator == 'not in' and False in value)
        domain = [('planned_date', '<', today), ('state', 'in', ('planned', 'in_lab'))]
        return domain if positive else ['!', '&'] + domain

    def _compute_capa_count(self):
        """Count the CAPAs of the sample."""
        for sample in self:
            sample.capa_count = len(sample._get_root().capa_ids)
            sample.root_ncr_id = sample.ncr_id or sample._get_root().ncr_id

    @api.depends('state', 'result', 'retest_of_id', 'retest_ids.state', 'retest_ids.result', 'retest_ids.reopen_locked')
    def _compute_reopen_locked(self):
        """Once any re-test of the chain has passed, no sample of the chain can be reopened."""
        for sample in self:
            root = sample._get_root()
            chain = root | root._get_followups()
            sample.reopen_locked = any(
                s.retest_of_id and s.state in ('verified', 'done') and s.result == 'pass' for s in chain)

    def _compute_retest_count(self):
        """Count the follow-up samples of the sample."""
        for sample in self:
            sample.retest_count = len(sample.retest_ids)

    def _prepare_line_vals(self):
        """Build the test lines from the tests and limits of the sampling point."""
        self.ensure_one()
        return [Command.create({
            'organism_id': test.organism_id.id,
            'target_limit': test.target_limit,
            'alert_limit': test.alert_limit,
            'action_limit': test.action_limit,
            'reference_standard': test.reference_standard,
            'incubation_hours': test.organism_id.incubation_hours,
        }) for test in self.site_id.test_ids]

    @api.onchange('site_id')
    def _onchange_site_id(self):
        """Take the responsible person and tests of the chosen sampling point."""
        if self.site_id and self.state == 'planned':
            self.responsible_id = self.site_id.responsible_id
            self.line_ids = [Command.clear()] + self._prepare_line_vals()

    @api.model_create_multi
    def create(self, vals_list):
        """Create samples with a reference and the tests of their sampling point."""
        for vals in vals_list:
            if vals.get('name', 'New') == 'New':
                if vals.get('retest_of_id'):
                    vals['name'] = self._next_retest_name(vals['retest_of_id'])
                else:
                    vals['name'] = self.env['ir.sequence'].next_by_code('fp.em.sample') or 'New'
        samples = super().create(vals_list)
        for sample, vals in zip(samples, vals_list):
            if not vals.get('line_ids') and sample.site_id:
                sample.line_ids = sample._prepare_line_vals()
        return samples

    @api.model
    def _next_retest_name(self, earlier_id):
        """Reference of a re-test: the original sample and RE1, RE2... like EM/2026/00047/RE1.
        A re-test of a re-test keeps counting on the original sample."""
        root = self.browse(earlier_id)._get_root()
        used = self.with_context(active_test=False).search([('name', '=like', root.name + '/RE%')]).mapped('name')
        numbers = [int(n[len(root.name) + 3:]) for n in used if n[len(root.name) + 3:].isdigit()]
        return "%s/RE%s" % (root.name, max(numbers, default=0) + 1)

    # ------------------------------------------------------------------
    # Workflow: Draft > Sampled > In Lab > Result Entered > Verified > Done
    # ------------------------------------------------------------------
    def _check_required_for(self, stage):
        """Make sure the details needed to leave the given stage are filled in."""
        needed = ['sampled_at', 'responsible_id', 'shift', 'production_status', 'lab_type']
        for sample in self:
            names = list(needed)
            if sample.lab_type == 'external':
                names.append('lab_name')
            missing = [sample._fields[n].string for n in names if not sample[n]]
            if missing:
                raise UserError(self.env._(
                    "Sample %(name)s: fill in %(fields)s first.", name=sample.name, fields=', '.join(missing)))

    def _check_state(self, state, action_text):
        """Refuse an action on a sample that is not in the stage it belongs to."""
        states = (state,) if isinstance(state, str) else state
        wrong = self.filtered(lambda s: s.state not in states)
        if wrong:
            labels = dict(self._fields['state'].selection)
            raise UserError(self.env._(
                "%(names)s cannot be %(action)s from its current stage (%(stage)s).",
                names=', '.join(wrong.mapped('name')), action=action_text,
                stage=', '.join(sorted({labels[s.state] for s in wrong}))))

    def action_collect(self):
        """Collect the sample and send it to the lab (draft to sampled / in lab)."""
        self._check_state('planned', self.env._("sent to the lab"))
        self.filtered(lambda s: s.state == 'planned')._check_required_for('planned')
        for sample in self.filtered(lambda s: s.state == 'planned'):
            if not sample.line_ids:
                raise UserError(self.env._(
                    "Sample %s has no tests. Add tests to the sampling point first.", sample.name))
            now = fields.Datetime.now()
            vals = {
                'state': 'in_lab',
                'sampled_at': sample.sampled_at or now,
                'sampled_date': fields.Date.context_today(self),
                'sample_label': sample.sample_label or sample.name,
                'responsible_id': sample.responsible_id.id or self.env.user.id,
            }
            if sample.lab_type == 'external':
                vals['date_sent'] = sample.date_sent or now
            sample.write(vals)
            if sample.lab_type != 'external':
                sample.line_ids.filtered(
                    lambda l: l.incubation_hours and not l.incubation_start).incubation_start = now

    def action_enter_results(self):
        """Confirm the results entered and judge the sample (QC Analyst only)."""
        if not _is_qc_analyst(self.env):
            raise UserError(self.env._("Only a QC Analyst can enter and confirm the results."))
        self._check_state('in_lab', self.env._("confirmed"))
        for sample in self.filtered(lambda s: s.state == 'in_lab'):
            pending = sample.line_ids.filtered(lambda l: l.state == 'pending')
            if pending:
                raise UserError(self.env._(
                    "Enter a result for: %s", ', '.join(pending.mapped('organism_id.name'))))
            now = fields.Datetime.now()
            incubating = sample.line_ids.filtered(lambda l: l.incubation_due and l.incubation_due > now)
            if incubating:
                raise UserError(self.env._(
                    "Still incubating, results cannot be confirmed yet: %s", ', '.join(
                        "%s (until %s)" % (l.organism_id.name, fields.Datetime.to_string(l.incubation_due))
                        for l in incubating)))
            sample.write({'state': 'result', 'analyst_id': self.env.user.id})
            sample._handle_excursion()

    def action_verify(self):
        """Verify the result (QA Manager only)."""
        if not _is_qa_manager(self.env):
            raise UserError(self.env._("Only a QA Manager can verify a sample."))
        self._check_state('result', self.env._("verified"))
        self.filtered(lambda s: s.state == 'result').write({
            'state': 'verified', 'verified_by_id': self.env.user.id,
            'verified_date': fields.Datetime.now()})

    def _get_root(self):
        """The first sample of a chain of re-tests."""
        self.ensure_one()
        sample = self
        while sample.retest_of_id:
            sample = sample.retest_of_id
        return sample

    def _get_followups(self):
        """All re-tests of the sample, and the re-tests of those re-tests."""
        self.ensure_one()
        followups = self.retest_ids
        pending = self.retest_ids
        while pending:
            pending = pending.retest_ids - followups
            followups |= pending
        return followups

    def action_close(self):
        """Close a verified sample (QA Manager only).
        An alert or fail closes only when a later re-test of the chain has passed. When the passing re-test
        is closed, the earlier failed samples of the chain are closed with it."""
        if not _is_qa_manager(self.env):
            raise UserError(self.env._("Only a QA Manager can close a sample."))
        self._check_state(('verified', 'done'), self.env._("closed"))  # done: closed with its passing re-test
        today = fields.Date.context_today(self)
        action = False
        for sample in self.filtered(lambda s: s.state == 'verified'):
            if sample.result in ('alert', 'action') and not sample._get_followups().filtered(
                    lambda r: r.state in ('verified', 'done') and r.result == 'pass'):
                raise UserError(self.env._(
                    "Sample %s can only be closed after a re-test has passed. If the latest re-test failed, "
                    "complete the next re-test first.", sample.name))
            sample.write({'state': 'done', 'done_date': today})
            if sample.result == 'pass' and sample.retest_of_id:
                earlier = sample.retest_of_id
                while earlier:
                    if earlier.state == 'verified':
                        earlier.write({'state': 'done', 'done_date': today})
                    earlier = earlier.retest_of_id
                action = sample._close_investigation() or action
        return action or True

    def _close_investigation(self):
        """A re-test passed and is closed: the corrective action worked, so close the CAPA and the NCR
        of the investigation. The passing re-test is the effectiveness verification."""
        self.ensure_one()
        root = self._get_root()
        ncr = root.ncr_id
        if not ncr or ncr.state == 'closed':
            return
        results = "; ".join(
            "%s %s %s (alert limit %s, action limit %s)" % (
                line.organism_id.name, line.count, line.unit or '', line.alert_limit, line.action_limit)
            for line in self.line_ids)
        reason = self.env._(
            "Re-test %(retest)s of %(root)s passed on %(date)s, verified by %(user)s. "
            "Results: %(results)s. The corrective action was effective, so the investigation is closed.",
            retest=self.name, root=root.name,
            date=fields.Date.to_string(self.done_date or fields.Date.context_today(self)),
            user=(self.verified_by_id or self.env.user).name, results=results)
        capas = (ncr.sudo().capa_ids | root.sudo().capa_ids).filtered(
            lambda c: c.state not in ('closed', 'cancel'))
        if self.env.context.get('fp_ask_closure'):
            return self.env['fp.closure.wizard']._fp_open_for(ncr, reason, capas=capas)
        capas._fp_auto_close(reason)
        if ncr.hold_id.state == 'open':
            ncr.hold_id.sudo().action_close('release', reason)
        ncr.sudo().action_close(reason)
        root.message_post(body=self.env._("NCR %s and its CAPA closed: %s", ncr.name, reason))

    def action_cancel(self):
        """Cancel the sample."""
        self.filtered(lambda s: s.state not in ('done', 'cancel')).write({'state': 'cancel'})

    @api.model
    def _edit_keys(self, vals):
        """The values that change the record itself, not its chatter or activities."""
        return [k for k in vals if not k.startswith(('message_', 'activity_', 'my_activity'))]

    def write(self, vals):
        """A closed sample cannot be edited; QA reopens it first (when a passing re-test has not closed the chain)."""
        if not self.env.context.get('fp_em_reopen') and self._edit_keys(vals):
            done = self.filtered(lambda s: s.state == 'done')
            if done:
                raise UserError(self.env._(
                    "%s is closed and cannot be edited.", ', '.join(done.mapped('name'))))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_closed(self):
        done = self.filtered(lambda s: s.state == 'done')
        if done:
            raise UserError(self.env._("%s is closed and cannot be deleted.", ', '.join(done.mapped('name'))))

    def action_reset(self):
        """Reopen the sample back to in lab (QA Manager only)."""
        if not _is_qa_manager(self.env):
            raise UserError(self.env._("Only a QA Manager can reopen a sample."))
        locked = self.filtered('reopen_locked')
        if locked:
            raise UserError(self.env._(
                "%s cannot be reopened: a re-test has passed and the investigation is closed.",
                ', '.join(locked.mapped('name'))))
        self.filtered(lambda s: s.state in ('result', 'verified', 'done')).with_context(fp_em_reopen=True).write({
            'state': 'in_lab', 'done_date': False, 'verified_by_id': False, 'verified_date': False})

    def _exceeded_text(self, level):
        """Describe the organisms that exceeded the given limit level."""
        self.ensure_one()
        lines = self.line_ids.filtered(lambda l: l.state == level)
        return ', '.join(
            "%s %s (limit %s)" % (
                line.organism_id.name, line.count,
                line.action_limit if level == 'action' else line.alert_limit)
            for line in lines)

    def _handle_excursion(self):
        """Alert or Fail: open an NCR and a CAPA, plan the follow-up swab and warn QA.
        A pathogen or a Zone 1 failure also puts the area on hold."""
        self.ensure_one()
        if self.result not in ('alert', 'action') or self.ncr_id or self.retest_ids:
            return
        if self.retest_of_id and self._get_root().ncr_id:
            return self._handle_repeat_excursion()
        failed = self.result == 'action'
        pathogen = any(l.organism_id.is_pathogen for l in self.line_ids.filtered(lambda l: l.state == 'action'))
        critical = failed and (self.zone == '1' or pathogen)
        severity = 'critical' if critical else ('major' if failed else 'minor')
        reason = self.hold_reason_id
        description = self.env._(
            "Environmental monitoring %(ref)s at %(site)s (zone %(zone)s): %(level)s - %(tests)s.",
            ref=self.name, site=self.site_id.display_name, zone=self.zone,
            level=self.env._("action limit exceeded") if failed else self.env._("alert limit exceeded"),
            tests=self._exceeded_text('action' if failed else 'alert'))
        # the hold reason (code em_over_limit) decides what opens: an NCR, and a CAPA under it
        if not reason or reason.creates_ncr:
            self.ncr_id = self.env['fp.ncr'].sudo().create({
                'description': description,
                'source': 'fp_safety', 'source_model': self._name, 'source_res_id': self.id,
                'severity': severity, 'plant_id': self.plant_id.id, 'company_id': self.company_id.id,
            })
            if not reason or reason.creates_capa:
                self._create_capa()
        self._create_retest()
        if failed:
            self._raise_hold(description)
        if failed:
            self.env['fp.alert'].notify('em_action', self)
        if failed:
            self.site_id.sudo().write({'area_hold': True})
            self.message_post(body=self.env._(
                "Area %s is on hold and restricted until the investigation and the re-test are complete.",
                self.site_id.display_name))

    def _raise_hold(self, description):
        """Hold the sample after a critical failure when a hold reason is set. The hold shares the NCR of
        the sample when there is one, so no second NCR is opened."""
        self.ensure_one()
        if not self.hold_reason_id or self.hold_id:
            return
        hold = self.env['fp.hold'].sudo().create({
            'reason_id': self.hold_reason_id.id, 'reason_note': description,
            'source_module': 'fp_safety', 'plant_id': self.plant_id.id, 'company_id': self.company_id.id,
            'release_rule': self.hold_reason_id.release_rule, 'ncr_id': self.ncr_id.id,
            'target_model': self._name, 'target_res_id': self.id, 'target_name': self.display_name,
        })
        if self.ncr_id:
            self.ncr_id.sudo().hold_id = hold
        self.hold_id = hold

    def action_view_hold(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': 'fp.hold', 'res_id': self.hold_id.id,
                'view_mode': 'form', 'target': 'current'}

    def _handle_repeat_excursion(self):
        """A re-test failed again: the corrective action did not work. Keep the one NCR and CAPA of the
        investigation, raise the NCR severity, plan the next re-test and warn QA."""
        self.ensure_one()
        root = self._get_root()
        ncr = root.ncr_id
        failed = self.result == 'action'
        pathogen = any(l.organism_id.is_pathogen for l in self.line_ids.filtered(lambda l: l.state == 'action'))
        critical = failed and (self.zone == '1' or pathogen)
        levels = ['minor', 'major', 'critical']
        new_level = 'critical' if critical else levels[min(levels.index(ncr.severity) + 1, 2)]
        self.ncr_id = ncr
        ncr.sudo().write({'severity': new_level})
        text = self.env._(
            "Re-test %(ref)s of %(root)s failed again: %(tests)s. The corrective action was not effective, "
            "review the CAPA and the root cause.",
            ref=self.name, root=root.name, tests=self._exceeded_text('action' if failed else 'alert'))
        ncr.sudo().message_post(body=text)
        root.message_post(body=text)
        self._create_retest()
        if failed:
            self.env['fp.alert'].notify('em_action', self)
        if failed:
            self.site_id.sudo().write({'area_hold': True})
            self.message_post(body=self.env._(
                "Area %s is on hold and restricted until the investigation and the re-test are complete.",
                self.site_id.display_name))

    def _create_capa(self):
        """Create the CAPA of the sample, through its NCR so the NCR cannot close before it."""
        self.ensure_one()
        capa = self.ncr_id._fp_open_capa(self.env._(
            "%(site)s (%(area)s): %(tests)s", site=self.site_id.display_name, area=self.line_id.display_name or '-',
            tests=self._exceeded_text('action') or self._exceeded_text('alert')))
        capa.write({'source': 'em', 'em_sample_id': self.id})
        return capa

    def _create_retest(self):
        """Create the follow-up sample taken after this one."""
        self.ensure_one()
        vals = self.site_id._prepare_sample_vals(fields.Date.context_today(self))
        vals.update(retest_of_id=self.id, note=self.env._("Follow-up swab after %s.", self.name))
        return self.env['fp.em.sample'].sudo().create(vals)

    @api.model
    def _cron_overdue_alerts(self):
        """Cron: alert once for each overdue sample."""
        late = self.search([('is_overdue', '=', True), ('overdue_alerted', '=', False)])
        for sample in late:
            self.env['fp.alert'].notify('em_overdue', sample)
        late.sudo().write({'overdue_alerted': True})

    # ------------------------------------------------------------------
    # Smart buttons
    # ------------------------------------------------------------------
    def action_create_capa(self):
        """Open the CAPA of this sample, creating it when missing."""
        self.ensure_one()
        root = self._get_root()
        capa = root.capa_ids[:1] or root._create_capa()
        return {
            'type': 'ir.actions.act_window', 'res_model': capa._name,
            'res_id': capa.id, 'view_mode': 'form',
        }

    def action_view_capa(self):
        """Open the CAPAs of this sample."""
        self.ensure_one()
        action = self.env['ir.actions.actions']._for_xml_id('fp_base.action_fp_capa')
        root = self._get_root()
        action['domain'] = [('em_sample_id', '=', root.id)]
        action['context'] = {'default_em_sample_id': root.id, 'default_source': 'em'}
        form = self.env.ref('fp_safety.view_fp_capa_form_em_sample')
        action['views'] = [(v, t) for v, t in action['views'] if t != 'form'] + [(form.id, 'form')]
        return action

    def action_view_ncr(self):
        """Open the NCR of this sample, or of the investigation a re-test belongs to."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window', 'res_model': 'fp.ncr',
            'res_id': (self.ncr_id or self.root_ncr_id).id, 'view_mode': 'form',
            'views': [(self.env.ref('fp_safety.fp_ncr_view_form_em').id, 'form')],
        }

    def action_view_retests(self):
        """Open the follow-up samples of this sample."""
        self.ensure_one()
        if len(self.retest_ids) == 1:  # one re-test: open its form straight away
            return {
                'type': 'ir.actions.act_window', 'res_model': self._name,
                'res_id': self.retest_ids.id, 'view_mode': 'form', 'views': [(False, 'form')],
            }
        action = self.env['ir.actions.actions']._for_xml_id('fp_safety.action_fp_em_sample')
        action['domain'] = [('retest_of_id', '=', self.id)]
        action['context'] = {}
        return action


class FpEmSampleLine(models.Model):
    _name = 'fp.em.sample.line'
    _description = 'Environmental Monitoring Result'
    _order = 'sample_id, id'

    sample_id = fields.Many2one('fp.em.sample', required=True, ondelete='cascade')
    site_id = fields.Many2one(related='sample_id.site_id', store=True)
    zone = fields.Selection(related='sample_id.zone', store=True)
    sampled_date = fields.Date(related='sample_id.sampled_date', store=True)
    organism_id = fields.Many2one('fp.em.organism', string='Organism / Test', required=True)
    unit = fields.Char(related='organism_id.unit')
    target_limit = fields.Float(digits=(16, 2))
    alert_limit = fields.Float(digits=(16, 2))
    action_limit = fields.Float(digits=(16, 2))
    reference_standard = fields.Selection(REFERENCE_STANDARDS)
    incubation_hours = fields.Float(
        digits=(16, 1), help="Hours this test must incubate. 0 means no incubation.")
    incubation_start = fields.Datetime(copy=False)
    incubation_due = fields.Datetime(
        'Ready to Read', compute='_compute_incubation_due', store=True,
        help="Incubation start plus the incubation hours. Empty when there is no incubation or it has not started.")
    count = fields.Float('Result', digits=(16, 2))
    result_entered = fields.Boolean(copy=False)
    state = fields.Selection([
        ('pending', 'Pending'), ('pass', 'Pass'), ('alert', 'Alert'), ('action', 'Fail'),
    ], compute='_compute_state', store=True)
    excursion = fields.Integer(compute='_compute_state', store=True, help="1 when the line is Alert or Fail.")
    note = fields.Char()

    @api.depends('incubation_start', 'incubation_hours')
    def _compute_incubation_due(self):
        """Time the test can be read: start of incubation plus its hours."""
        for line in self:
            line.incubation_due = (
                line.incubation_start + timedelta(hours=line.incubation_hours)
                if line.incubation_start and line.incubation_hours else False)

    @api.depends('count', 'result_entered', 'alert_limit', 'action_limit')
    def _compute_state(self):
        """Judge the count against the alert and action limits."""
        for line in self:
            if not line.result_entered:
                line.state = 'pending'
            elif line.count > line.action_limit:
                line.state = 'action'
            elif line.count > line.alert_limit:
                line.state = 'alert'
            else:
                line.state = 'pass'
            line.excursion = 1 if line.state in ('alert', 'action') else 0

    @api.onchange('count')
    def _onchange_count(self):
        """Mark the result as entered as soon as a count is typed."""
        self.result_entered = True

    def _check_can_enter(self, vals):
        """Only a QC Analyst can enter counts, and only until the results are confirmed."""
        if 'count' in vals and not (
                self.env.su or _is_qc_analyst(self.env)):
            raise UserError(self.env._("Only a QC Analyst can enter results."))
        if 'count' in vals or 'result_entered' in vals:
            locked = self.filtered(lambda l: l.sample_id.state not in ('planned', 'in_lab'))
            if locked:
                raise UserError(self.env._(
                    "The results of %s are confirmed and cannot be changed. Reopen the sample first.",
                    ', '.join(locked.mapped('sample_id.name'))))

    @api.model_create_multi
    def create(self, vals_list):
        """Create lines; entering a count marks the result as entered."""
        self._check_sample_open(self.env['fp.em.sample'].browse([v['sample_id'] for v in vals_list if v.get('sample_id')]))
        for vals in vals_list:
            self._check_can_enter(vals)
            if 'count' in vals and 'result_entered' not in vals:
                vals['result_entered'] = True
            elif 'result_entered' not in vals and self._is_absence_test(vals):
                # alert and action limit 0: nothing may be found, so the line starts as Pass with 0;
                # the lab only types a count when the organism is found, which then fails it
                vals.update(count=0, result_entered=True)
        return super().create(vals_list)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_closed_sample(self):
        self._check_sample_open(self.sample_id)

    @api.model
    def _is_absence_test(self, vals):
        """True for a test whose alert and action limits are both 0 (organism must be absent)."""
        return vals.get('alert_limit', 0) == 0 and vals.get('action_limit', 0) == 0 \
            and 'alert_limit' in vals and 'action_limit' in vals

    def _check_sample_open(self, samples):
        closed = samples.filtered(lambda s: s.state == 'done')
        if closed:
            raise UserError(self.env._(
                "The tests of %s cannot be changed: the sample is closed.", ', '.join(closed.mapped('name'))))

    def write(self, vals):
        """Write lines; entering a count marks the result as entered."""
        self._check_sample_open(self.sample_id)
        self._check_can_enter(vals)
        if 'count' in vals and 'result_entered' not in vals:
            vals['result_entered'] = True
        return super().write(vals)
