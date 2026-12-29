# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.exceptions import UserError


class FpQualityOos(models.Model):
    _name = 'fp.quality.oos'
    _description = 'Out-of-Specification Investigation'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'fp.audit.mixin']
    _order = 'id desc'
    _fp_audit_fields = ('conclusion', 'lab_error_found')
    _fp_audit_state_field = 'state'

    name = fields.Char('Reference', default='New', readonly=True, copy=False)
    check_line_id = fields.Many2one(
        'fp.quality.check.line', string='Failed Result', required=True, ondelete='restrict')
    check_id = fields.Many2one(related='check_line_id.check_id', store=True)
    product_id = fields.Many2one(related='check_line_id.product_id', store=True)
    lot_id = fields.Many2one(related='check_line_id.lot_id', store=True)
    parameter = fields.Char(related='check_line_id.name', store=True)
    original_value = fields.Float(related='check_line_id.measured_value', digits=(16, 4))
    limits = fields.Char(related='check_line_id.limit_display')
    check_state = fields.Selection(related='check_id.state')
    test_type = fields.Selection(related='check_line_id.test_type')
    original_result = fields.Selection(related='check_line_id.result_select', string='Original Result')
    original_observation = fields.Char(related='check_line_id.result_text', string='Original Observation')
    state = fields.Selection([
        ('phase1', 'Phase 1 - Laboratory Assessment'),
        ('phase2', 'Phase 2 - Full Investigation'),
        ('closed', 'Closed'),
        ('cancel', 'Cancelled'),
    ], default='phase1', tracking=True, copy=False)
    # Phase 1
    lab_error_found = fields.Boolean('Laboratory Error Found', tracking=True)
    lab_assessment = fields.Text('Laboratory Assessment')
    retest_value = fields.Float(digits=(16, 4))
    retest_result = fields.Selection(
        [('pass', 'Pass'), ('fail', 'Fail')], string='Retest Result',
        help="Laboratory retest outcome of a Pass / Fail parameter.")
    retest_observation = fields.Char(
        string='Retest Observation', help="Laboratory observation of the retest of a Text parameter.")
    retest_done = fields.Boolean()
    retest_in_limits = fields.Boolean(
        compute='_compute_retest_in_limits',
        help="The laboratory retest passed: its value is within the limits, or a Pass / Fail retest is Pass.")
    # Phase 2
    batch_impact = fields.Text('Impact on Other Lots / Batches')
    # Conclusion
    conclusion = fields.Selection([
        ('invalid', 'Invalidated (assignable laboratory error)'),
        ('confirmed', 'Confirmed OOS'),
    ], tracking=True, copy=False)
    conclusion_note = fields.Text()
    closed_by_id = fields.Many2one('res.users', readonly=True, copy=False)
    closed_date = fields.Date(readonly=True, copy=False)
    capa_ids = fields.One2many('fp.capa', 'oos_id', string='CAPA')
    capa_count = fields.Integer(compute='_compute_capa_count')
    ncr_id = fields.Many2one(related='check_id.ncr_id', store=True)
    month = fields.Char(compute='_compute_month', store=True)
    company_id = fields.Many2one('res.company', default=lambda s: s.env.company)

    @api.depends('retest_done', 'retest_value', 'retest_result', 'retest_observation', 'check_line_id.test_type', 'check_line_id.has_min', 'check_line_id.min_value',
                 'check_line_id.has_max', 'check_line_id.max_value')
    def _compute_retest_in_limits(self):
        """Flag the OOS when its laboratory retest passed: in limits for a numeric parameter, Pass otherwise (a Text retest also needs its observation)."""
        for rec in self:
            line = rec.check_line_id
            if line.test_type == 'numeric':
                rec.retest_in_limits = bool(
                    rec.retest_done and not (line.has_min and rec.retest_value < line.min_value)
                    and not (line.has_max and rec.retest_value > line.max_value))
            elif line.test_type == 'text':
                rec.retest_in_limits = bool(
                    rec.retest_done and rec.retest_observation and rec.retest_result == 'pass')
            else:
                rec.retest_in_limits = bool(rec.retest_done and line and rec.retest_result == 'pass')

    @api.depends('create_date')
    def _compute_month(self):
        """Store the month the OOS was opened, for reports."""
        for rec in self:
            rec.month = (rec.create_date or fields.Datetime.now()).strftime('%Y-%m')

    def _compute_capa_count(self):
        """Count the CAPAs raised from this OOS."""
        for rec in self:
            rec.capa_count = len(rec.capa_ids)

    @api.model_create_multi
    def create(self, vals_list):
        """Give each new OOS investigation its next reference number."""
        for vals in vals_list:
            if vals.get('name', 'New') == 'New':
                vals['name'] = self.env['ir.sequence'].next_by_code('fp.quality.oos') or 'New'
        return super().create(vals_list)

    def action_phase2(self):
        """Escalate to Phase 2; needs the lab assessment and no laboratory error."""
        for rec in self:
            if not rec.lab_assessment:
                raise UserError(self.env._("Complete the laboratory assessment first."))
            if rec.lab_error_found:
                raise UserError(self.env._(
                    "A laboratory error was found: invalidate the OOS instead of starting Phase 2."))
        self.write({'state': 'phase2'})

    def action_close(self):
        """Close the investigation with its conclusion and decide the holds (QA Manager only)."""
        if not self.env.user.has_group('fp_base.group_fp_qa_manager'):
            raise UserError(self.env._("Only a QA Manager can close an OOS investigation."))
        for rec in self:
            if not rec.conclusion:
                raise UserError(self.env._("Choose a conclusion."))
            if rec.conclusion == 'invalid' and not rec.lab_error_found:
                raise UserError(self.env._("Only an assignable laboratory error can invalidate an OOS."))
            rec.write({
                'state': 'closed', 'closed_by_id': self.env.user.id,
                'closed_date': fields.Date.context_today(self),
            })
            rec._close_holds()
        return self.check_id._fp_auto_pass_from_oos() or True

    def _close_holds(self):
        """Once every OOS of the check is closed, decide the holds raised by the check.

        Any confirmed OOS rejects the lot; if all were invalidated the holds are released and
        the lot goes back to Quarantine so that a retest decides.
        """
        self.ensure_one()
        siblings = self.check_id.oos_ids
        if any(o.state not in ('closed', 'cancel') for o in siblings):
            return
        holds = self.check_id.hold_ids.filtered(lambda h: h.state == 'open')
        if not holds:
            return
        confirmed = any(o.conclusion == 'confirmed' for o in siblings)
        reason = self.env._(
            "OOS %(ref)s closed: %(conclusion)s.", ref=self.name,
            conclusion=dict(self._fields['conclusion'].selection)[self.conclusion])
        holds.action_close('reject' if confirmed else 'release', reason)
        if not confirmed:
            for lot in holds.lot_id:
                if lot.fp_qa_state == 'released':
                    lot.sudo().with_context(fp_reason=reason).fp_qa_state = 'quarantine'

    def action_cancel(self):
        """Cancel the investigation (its check or transfer was cancelled)."""
        self.write({'state': 'cancel'})

    def action_create_capa(self):
        """Open a CAPA raised from this OOS (not when its QC check passed)."""
        self.ensure_one()
        if self.check_id.state == 'pass':
            raise UserError(self.env._("The QC check passed, so no CAPA is needed."))
        capa = self.env['fp.capa'].create({
            'title': self.name,
            'source': 'oos', 'oos_id': self.id, 'check_id': self.check_id.id,
            'product_id': self.product_id.id, 'lot_id': self.lot_id.id,
            'description': self.env._(
                "Parameter %(p)s out of specification: result %(r)s, limits %(l)s",
                p=self.parameter, r=self.original_value, l=self.limits),
        })
        return {
            'type': 'ir.actions.act_window', 'res_model': capa._name,
            'res_id': capa.id, 'view_mode': 'form',
        }

    def action_view_capa(self):
        """Open the CAPAs linked to this OOS."""
        self.ensure_one()
        action = self.env['ir.actions.actions']._for_xml_id('fp_base.action_fp_capa')
        action['domain'] = [('oos_id', '=', self.id)]
        action['context'] = {'default_oos_id': self.id, 'default_source': 'oos'}
        return action
