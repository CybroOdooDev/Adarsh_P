# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

from .fp_quality_test_template import CHECK_TYPES, TEST_TYPES


class FpQualityCheck(models.Model):
    _name = 'fp.quality.check'
    _description = 'QC Check'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'fp.audit.mixin']
    _order = 'id desc'
    _check_company_auto = True
    _fp_audit_fields = ('lot_id', 'template_id', 'blocking')
    _fp_audit_state_field = 'state'

    name = fields.Char('Reference', default='New', readonly=True, copy=False)
    check_type = fields.Selection(CHECK_TYPES, required=True, default='receipt', tracking=True)
    state = fields.Selection([
        ('draft', 'To Do'),
        ('in_progress', 'In Progress'),
        ('pass', 'Passed'),
        ('fail', 'Failed'),
        ('cancel', 'Cancelled'),
    ], default='draft', tracking=True, copy=False, index=True)
    product_id = fields.Many2one(
        'product.product', required=True, tracking=True, check_company=True)
    lot_id = fields.Many2one(
        'stock.lot', string='Lot', tracking=True, check_company=True,
        domain="[('product_id', '=', product_id)]")
    lot_ids = fields.Many2many('stock.lot', compute='_compute_lot_ids', string='Lots Covered')
    lot_names = fields.Char(
        'Lot/Serial Numbers', compute='_compute_lot_ids',
        help="Lot or serial numbers entered on the receipt, also before the lot record exists.")
    picking_id = fields.Many2one('stock.picking', string='Transfer', copy=False, index=True)
    move_id = fields.Many2one('stock.move', copy=False)
    origin = fields.Char(help="Free reference: process order, stage, work centre...")
    stage = fields.Char()
    template_id = fields.Many2one(
        'fp.quality.test.template', string='QC Template', tracking=True,
        domain="['|', ('product_id', '=', product_id), '&', ('product_id', '=', False), ('check_type', '=', check_type)]",
        help="Only the templates of the product of the check, and those for every product, are offered.")
    lines_template_id = fields.Many2one(
        'fp.quality.test.template', string='Template of the Tests', copy=False,
        help="The template the test lines were generated from; Regenerate Tests is offered when the "
             "QC template is changed to another one.")
    spec_id = fields.Many2one('fp.quality.spec', string='Specification')
    lot_qty = fields.Float('Lot Quantity')
    sample_size = fields.Float(
        help="Quantity taken as sample, in the unit of the product.")
    sample_uom_id = fields.Many2one(related='product_id.uom_id', string='Sample Unit')
    sampled_by_id = fields.Many2one('res.users', string='Sampled By', copy=False)
    sampled_date = fields.Datetime('Sampled On', copy=False)
    sample_location = fields.Char(
        'Sampled From', copy=False, help="Where the sample was taken: tank, silo, pallet, line...")
    blocking = fields.Boolean(
        default=True, help="A blocking check must pass before the transfer can be validated.")
    user_id = fields.Many2one('res.users', string='Analyst', default=lambda s: s.env.user, tracking=True)
    date_done = fields.Datetime('Validated On', readonly=True, copy=False)
    done_by_id = fields.Many2one('res.users', string='Validated By', readonly=True, copy=False)
    line_ids = fields.One2many('fp.quality.check.line', 'check_id', string='Results', copy=False)
    company_id = fields.Many2one('res.company', default=lambda s: s.env.company, required=True)
    note = fields.Html()
    oos_ids = fields.One2many('fp.quality.oos', 'check_id', string='OOS Investigations')
    hold_ids = fields.Many2many('fp.hold', string='Holds Raised', copy=False, readonly=True)
    ncr_id = fields.Many2one('fp.ncr', string='NCR', copy=False, readonly=True)
    retest_of_id = fields.Many2one(
        'fp.quality.check', string='Retest Of', copy=False, readonly=True, index=True,
        help="The failed check (laboratory error) that this check repeats.")
    retest_ids = fields.One2many('fp.quality.check', 'retest_of_id', string='Retests')
    retest_count = fields.Integer(compute='_compute_retest_count')
    can_retest = fields.Boolean(compute='_compute_can_retest')
    oos_count = fields.Integer(compute='_compute_oos_count')
    capa_count = fields.Integer(compute='_compute_capa_count')

    @api.depends('lot_id', 'picking_id', 'product_id')
    def _compute_lot_ids(self):
        """Collect the lots covered by the check: its own lot, else the lots on its transfer lines."""
        for check in self:
            lots = check.lot_id
            names = lots.mapped('name')
            if not lots and check.picking_id:
                lines = check.picking_id.move_line_ids.filtered(lambda l: l.product_id == check.product_id)
                lots = lines.lot_id
                names = [l.lot_id.name or l.lot_name for l in lines if l.lot_id or l.lot_name]
            check.lot_ids = lots
            check.lot_names = ', '.join(dict.fromkeys(names))

    def _fp_sync_receipt_lots(self):
        """Create the lots typed on the receipt lines and attach them to the check.

        The lot must exist before the result is known, otherwise a failed check
        has nothing to put on hold.
        """
        for check in self.filtered('picking_id'):
            lines = check.sudo().picking_id.move_line_ids.filtered(
                lambda l: l.product_id == check.product_id)
            for line in lines.filtered(lambda l: l.lot_name and not l.lot_id):
                lot = self.env['stock.lot'].sudo().search([
                    ('product_id', '=', line.product_id.id), ('name', '=', line.lot_name),
                    ('company_id', '=', check.company_id.id)], limit=1)
                if not lot:
                    lot = self.env['stock.lot'].sudo().create({
                        'name': line.lot_name, 'product_id': line.product_id.id,
                        'company_id': check.company_id.id})
                line.lot_id = lot
            check.invalidate_recordset(['lot_ids', 'lot_names'])
            if not check.lot_id and len(check.lot_ids) == 1:
                check.lot_id = check.lot_ids

    def _fp_capa_domain(self):
        """The CAPAs of this check: raised for it, or from its NCR."""
        self.ensure_one()
        domain = [('check_id', '=', self.id)]
        if self.ncr_id:
            domain = ['|', ('ncr_id', '=', self.ncr_id.id)] + domain
        return domain

    @api.depends('ncr_id')
    def _compute_capa_count(self):
        """Count the CAPAs raised for this check."""
        for check in self:
            check.capa_count = self.env['fp.capa'].sudo().search_count(check._fp_capa_domain()) \
                if check.id else 0

    def _compute_oos_count(self):
        """Count the OOS investigations opened by this check."""
        for check in self:
            check.oos_count = len(check.oos_ids)

    # ------------------------------------------------------------------
    # Generation
    # ------------------------------------------------------------------
    @api.model_create_multi
    def create(self, vals_list):
        """Create checks: set the reference and sampling plan, and generate the test lines."""
        for vals in vals_list:
            if vals.get('name', 'New') == 'New':
                vals['name'] = self.env['ir.sequence'].next_by_code('fp.quality.check') or 'New'
        checks = super().create(vals_list)
        for check in checks:
            if not check.line_ids:
                check._generate_lines()
            else:
                check.lines_template_id = check.template_id
        return checks

    def write(self, vals):
        """Write the check; when the template changes, the specification follows it."""
        # the specification follows the template, also when the template is changed by code
        if 'template_id' in vals and 'spec_id' not in vals:
            vals['spec_id'] = self.env['fp.quality.test.template'].browse(vals['template_id']).spec_id.id
        if 'blocking' in vals and not self._fp_is_qa_manager():
            raise UserError(self.env._("Only a QA Manager can change whether a check blocks the transfer."))
        return super().write(vals)

    def _fp_is_qa_manager(self):
        """Tell whether the current user may override QC decisions (the system itself always may)."""
        return self.env.su or self.env.user.has_group('fp_base.group_fp_qa_manager')

    def _generate_lines(self):
        """Fill result lines from the template, else from the approved specification."""
        for check in self:
            template = check.template_id
            if not template:
                template = self.env['fp.quality.test.template']._find_for(
                    check.product_id, check.check_type)
                if template:
                    check.template_id = template
            if template and template.line_ids:
                values = [l._to_check_line_values() for l in template.line_ids]
                spec = template.spec_id
            else:
                spec = self.env['fp.quality.spec']._find_approved(check.product_id, check.check_type)
                values = spec._get_test_line_values() if spec else []
            if spec and not check.spec_id:
                check.spec_id = spec
            if values:
                check.line_ids = [(0, 0, v) for v in values]
            check.lines_template_id = template

    def action_generate_lines(self):
        """Rebuild the test lines, specification and plan from the current template (To Do checks only)."""
        for check in self:
            if check.state != 'draft':
                raise UserError(self.env._("Tests can only be regenerated while the check is To Do."))
            # the tests and the specification follow the (possibly changed) template
            check.write({'line_ids': [(5, 0, 0)], 'spec_id': False})
            check._generate_lines()

    @api.onchange('template_id')
    def _onchange_template_id(self):
        """Copy the sampling plan, specification and check type of the chosen template."""
        if self.template_id:
            self.spec_id = self.template_id.spec_id
            self.check_type = self.template_id.check_type

    # ------------------------------------------------------------------
    # Workflow
    # ------------------------------------------------------------------
    def action_start(self):
        """Start the check (To Do to In Progress); it needs test lines."""
        self._fp_sync_receipt_lots()
        for check in self:
            if not check.line_ids:
                raise UserError(self.env._(
                    "Check %s has no test lines. Select a template or an approved specification.",
                    check.name))
        self.filtered(lambda c: c.state == 'draft').write({'state': 'in_progress'})

    def action_validate(self):
        """Validate the check: all results must be entered; pass or fail it and run the pass or fail follow-up."""
        for check in self:
            if check.state not in ('draft', 'in_progress'):
                continue
            check._fp_sync_receipt_lots()
            if check.picking_id and check.product_id.tracking and not check.lot_ids:
                raise UserError(self.env._(
                    "Enter the lot/serial number of %(product)s on receipt %(picking)s before "
                    "validating this check.",
                    product=check.product_id.display_name, picking=check.picking_id.name))
            if not check.line_ids:
                raise UserError(self.env._("Check %s has no test lines.", check.name))
            check.line_ids._fp_check_results_entered()
            failed = check.line_ids.filtered(lambda l: l.state == 'fail')
            self.env['fp.gate'].enforce('qc_entry', check)
            check.write({
                'state': 'fail' if failed else 'pass',
                'date_done': fields.Datetime.now(),
                'done_by_id': self.env.user.id,
            })
            if failed:
                check._on_fail(failed)
            else:
                check._on_pass()
            check.lot_ids._fp_evaluate_release()
        if self.env.context.get('fp_ask_closure'):
            retests = self.filtered(lambda c: c.state == 'pass' and c.retest_of_id)
            action = retests and self.env['fp.closure.wizard']._fp_open_for(
                retests.retest_of_id.ncr_id,
                self.env._("Retest %s passed.", ', '.join(retests.mapped('name'))))
            if action:
                return action
        return True

    def _on_fail(self, failed_lines):
        """Follow-up of a failed check: open one OOS per failed line, hold the lots, raise the NCR and alert QA."""
        self.ensure_one()
        oos_model = self.env['fp.quality.oos']
        for line in failed_lines:
            oos_model.create({'check_line_id': line.id})
        note = self.env._(
            "QC check %(check)s failed: %(params)s",
            check=self.name, params=', '.join(failed_lines.mapped('name')))
        holds = self.env['fp.hold']
        for lot in self.lot_ids:
            holds |= self.env['fp.hold'].create_hold(
                lot=lot, reason_code='qc_failed', source_module='fp_base', note=note)
        # the worst failed defect class sets the NCR severity
        rank = {'minor': 0, 'major': 1, 'critical': 2}
        severity = max(failed_lines.mapped('defect_class') or ['major'], key=rank.get)
        if holds:
            self.hold_ids = holds
            self.ncr_id = holds.ncr_id[:1]
            self.ncr_id.sudo().write({
                'severity': severity,
                'source': self.env._("QC Check %s", self.name),
                'source_model': self._name, 'source_res_id': self.id,
            })
        else:
            # no lot yet: the QC-failed hold reason still decides whether an NCR (and its CAPA) is raised
            reason = self.env['fp.hold.reason'].sudo().search([('code', '=', 'qc_failed')], limit=1)
            if reason.creates_ncr:
                self.ncr_id = self.env['fp.ncr'].sudo().create({
                    'description': note, 'source': self.env._("QC Check %s", self.name),
                    'source_model': self._name, 'source_res_id': self.id, 'severity': severity,
                    'company_id': self.company_id.id,
                })
                if reason.creates_capa:
                    self.ncr_id._fp_create_capa()
        self.env['fp.alert'].notify('qc_failed', self)
        if self.check_type == 'receipt':  # the raw material flow
            self._fp_raise_capa_by_reason(failed_lines)

    def _fp_raise_capa_by_reason(self, failed_lines):
        """Open the CAPA of the failure when the hold reason (QC check failed) is set to create one,
        and start the NCR review. The Creates a CAPA setting of the reason decides."""
        self.ensure_one()
        reason = self.env['fp.hold.reason'].search([('code', '=', 'qc_failed')], limit=1)
        ncr = self.ncr_id
        if not (reason.creates_capa and ncr):
            return
        ncr._fp_complete_capa({
            'check_id': self.id,
            'product_id': self.product_id.id,
            'lot_id': self.lot_id.id,
            'corrective_action': self.env._(
                "Find why %(params)s failed, decide what happens to the material, and correct the cause.",
                params=', '.join(failed_lines.mapped('name'))),
        })

    def _on_pass(self):
        """Follow-up of a passed check (extended by other modules, e.g. retention samples)."""
        self.ensure_one()

    @api.depends('state', 'oos_ids.state', 'oos_ids.conclusion', 'oos_ids.retest_in_limits')
    def _compute_can_retest(self):
        """Offer a retest: check failed, every OOS a closed lab error, one retest in limits."""
        for check in self:
            oos = check.oos_ids
            check.can_retest = bool(
                check.state == 'fail' and oos
                and all(o.state == 'closed' and o.conclusion == 'invalid' for o in oos)
                and any(o.retest_in_limits for o in oos))

    def _compute_retest_count(self):
        """Count the retests of this check."""
        for check in self:
            check.retest_count = len(check.retest_ids)

    def action_create_retest(self):
        """Repeat a check that failed on a laboratory error.

        Allowed once every OOS of the check is closed as Invalidated; a confirmed OOS rejects the
        lot, so there is nothing to retest.
        """
        self.ensure_one()
        if self.state != 'fail':
            raise UserError(self.env._("Only a failed check can be retested."))
        if not self.oos_ids or any(o.state != 'closed' for o in self.oos_ids):
            raise UserError(self.env._(
                "Close the OOS investigation first: a retest is only possible after the OOS is "
                "invalidated for a laboratory error."))
        if any(o.conclusion != 'invalid' for o in self.oos_ids):
            raise UserError(self.env._(
                "The OOS was confirmed, so the lot is rejected and cannot be retested."))
        if not any(o.retest_in_limits for o in self.oos_ids):
            raise UserError(self.env._(
                "The laboratory retest of the OOS is not within the limits (or not recorded), "
                "so a new check cannot be created yet."))
        retest = self.retest_ids.filtered(lambda c: c.state in ('draft', 'in_progress'))[:1]
        if not retest:
            retest = self.create({
                'check_type': self.check_type, 'product_id': self.product_id.id,
                'lot_id': self.lot_id.id, 'picking_id': self.picking_id.id, 'move_id': self.move_id.id,
                'template_id': self.template_id.id, 'spec_id': self.spec_id.id,
                'sample_size': self.sample_size, 'blocking': self.blocking,
                'lot_qty': self.lot_qty, 'origin': self.origin, 'stage': self.stage,
                'company_id': self.company_id.id, 'retest_of_id': self.id,
            })
            retest.message_post(body=self.env._("Retest of %s (laboratory error).", self.name))
            self.message_post(body=self.env._("Retest %s created.", retest.name))
        return {
            'type': 'ir.actions.act_window', 'res_model': self._name,
            'res_id': retest.id, 'view_mode': 'form',
        }

    def action_view_retests(self):
        """Open the retests of this check."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window', 'res_model': self._name, 'name': self.env._("Retests"),
            'view_mode': 'list,form', 'domain': [('id', 'in', self.retest_ids.ids)],
        }

    def _fp_auto_pass_from_oos(self):
        """Pass a failed check once every OOS of it is closed as a laboratory error with a retest in limits.

        The invalidated results are replaced by the OOS retest values, then the check passes and
        runs the normal pass follow-up (retention sample, lot release).

        With the ``fp_ask_closure`` context the NCR and CAPA are not closed here: the
        action of the wizard asking what to do with them is returned.
        """
        ask = self.env.context.get('fp_ask_closure')
        ask_ncrs, ask_capas, passed = self.env['fp.ncr'], self.env['fp.capa'], []
        for check in self:
            oos = check.oos_ids.filtered(lambda o: o.state != 'cancel')
            if check.state != 'fail' or not oos or not all(
                    o.state == 'closed' and o.conclusion == 'invalid' and o.retest_in_limits for o in oos):
                continue
            for rec in oos:
                line = rec.check_line_id
                vals = {'analyst_id': line.analyst_id.id, 'tested_date': line.tested_date}
                if line.test_type == 'numeric':
                    vals['measured_value'] = rec.retest_value
                else:
                    vals['result_select'] = 'pass'
                    if line.test_type == 'text':
                        vals['result_text'] = rec.retest_observation
                line.with_context(fp_oos_retest=True).write(vals)
            check.write({
                'state': 'pass', 'date_done': fields.Datetime.now(), 'done_by_id': self.env.user.id,
            })
            check.message_post(body=self.env._(
                "Passed automatically: every OOS was a laboratory error and its retest is within the limits."))
            check._on_pass()
            check.lot_ids._fp_evaluate_release()
            if not ask and check.ncr_id and check.ncr_id.state != 'closed':
                reason = self.env._(
                    "OOS invalidated (laboratory error) and the retest passed: QC check %s passed.", check.name)
                check.ncr_id.sudo().action_close(reason)
                check.message_post(body=self.env._("NCR %s closed: %s", check.ncr_id.name, reason))
            # the CAPAs raised for this failure are no longer needed
            linked = ['|', ('check_id', '=', check.id), ('oos_id', 'in', oos.ids)]
            if check.ncr_id:
                linked = ['|', ('ncr_id', '=', check.ncr_id.id)] + linked
            capas = check.sudo().env['fp.capa'].search(
                [('state', 'not in', ('closed', 'cancel'))] + linked)
            if ask:
                ask_ncrs |= check.ncr_id
                ask_capas |= capas
                passed.append(check.name)
            elif capas:
                capas._fp_auto_close(self.env._(
                    "OOS invalidated (laboratory error) and the retest passed: QC check %s passed.", check.name))
                check.message_post(body=self.env._("CAPA closed: %s", ', '.join(capas.mapped('name'))))
        if passed:
            return self.env['fp.closure.wizard']._fp_open_for(
                ask_ncrs, self.env._("QC check %s passed on retest.", ', '.join(passed)), capas=ask_capas)
        return False

    def _fp_follow_move_quantity(self):
        """Set the lot quantity to the quantity of the check's move (what was really received)."""
        for check in self.filtered(lambda c: c.move_id and c.state != 'cancel'):
            check.lot_qty = check.move_id.product_uom_qty

    def action_cancel(self):
        """Cancel the check and everything it raised.

        Its OOS investigations, CAPA and certificates are cancelled, the holds it opened are
        released and its NCR is closed, so nothing is left open for a check that no longer counts.
        """
        if not self._fp_is_qa_manager():
            raise UserError(self.env._("Only a QA Manager can cancel a quality check."))
        reason = self.env._("Quality check cancelled.")
        for check in self:
            check.sudo().oos_ids.filtered(lambda o: o.state != 'cancel').action_cancel()
            capas = check.sudo().env['fp.capa'].search(
                ['|', ('check_id', '=', check.id), ('oos_id', 'in', check.oos_ids.ids),
                 ('state', '!=', 'cancel')])
            capas.action_cancel()
            holds = check.sudo().hold_ids.filtered(lambda h: h.state == 'open')
            holds.action_close('release', reason)
            ncr = check.sudo().ncr_id
            if ncr and ncr.state != 'closed' and not ncr.hold_id.filtered(lambda h: h.state == 'open'):
                ncr.action_close(reason)
        self.write({'state': 'cancel'})
        coas = self.env['fp.quality.coa'].sudo().search(
            [('check_ids', 'in', self.ids), ('state', '!=', 'cancel')])
        coas.filtered(lambda c: all(k.state == 'cancel' for k in c.check_ids)).action_cancel()

    def action_create_coa(self):
        """Create and fill a Certificate of Analysis for the check's lot."""
        self.ensure_one()
        coa = self.env['fp.quality.coa'].create({
            'lot_id': self.lot_id.id, 'product_id': self.product_id.id,
            'picking_id': self.picking_id.id,
        })
        coa.action_generate()
        return {
            'type': 'ir.actions.act_window', 'res_model': 'fp.quality.coa',
            'res_id': coa.id, 'view_mode': 'form',
        }

    def action_view_ncr(self):
        """Open the NCR raised by this check."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window', 'res_model': 'fp.ncr',
            'res_id': self.ncr_id.id, 'view_mode': 'form',
        }

    def action_view_capa(self):
        """Open the CAPAs of this check."""
        self.ensure_one()
        action = self.env['ir.actions.actions']._for_xml_id('fp_base.action_fp_capa')
        action['domain'] = self._fp_capa_domain()
        action['context'] = {'default_check_id': self.id, 'default_ncr_id': self.ncr_id.id, 'default_source': 'check'}
        return action

    def action_view_oos(self):
        """Open the OOS investigations of this check."""
        self.ensure_one()
        action = self.env['ir.actions.actions']._for_xml_id('fp_base.action_fp_quality_oos')
        action['domain'] = [('check_id', '=', self.id)]
        return action

    def unlink(self):
        """Refuse to delete validated checks; they must be cancelled."""
        if any(c.state in ('pass', 'fail') for c in self):
            raise UserError(self.env._("Validated checks cannot be deleted; cancel them instead."))
        return super().unlink()


class FpQualityCheckLine(models.Model):
    _name = 'fp.quality.check.line'
    _description = 'QC Check Result Line'
    _order = 'check_id, sequence, id'

    check_id = fields.Many2one('fp.quality.check', required=True, ondelete='cascade', index=True)
    sequence = fields.Integer(default=10)
    parameter_id = fields.Many2one('fp.qc.parameter', string='QC Parameter')
    name = fields.Char('Parameter', required=True, copy=True)
    test_type = fields.Selection(TEST_TYPES, required=True, default='numeric')
    method = fields.Char('Test Method')
    unit = fields.Char()
    has_min = fields.Boolean(default=True)
    min_value = fields.Float('Min', digits=(16, 4))
    has_max = fields.Boolean(default=True)
    max_value = fields.Float('Max', digits=(16, 4))
    defect_class = fields.Selection(
        [('critical', 'Critical'), ('major', 'Major'), ('minor', 'Minor')],
        string='Defect Class', default='major', required=True,
        help="Severity of a failure of this parameter. The worst failed class sets the NCR severity.")
    # Lab result entry
    measured_value = fields.Float('Result', digits=(16, 4))
    value_entered = fields.Boolean(copy=False)
    result_select = fields.Selection(
        [('pass', 'Pass'), ('fail', 'Fail')], string='Pass / Fail',
        help="Verdict of a Pass / Fail parameter, or of the observation written for a Text parameter.")
    result_text = fields.Char('Observation')
    lab_name = fields.Char('Laboratory')
    analyst_id = fields.Many2one('res.users', string='Tested By')
    tested_date = fields.Datetime('Tested On')
    state = fields.Selection([
        ('pending', 'Pending'), ('pass', 'Pass'), ('fail', 'Fail'), ('cancel', 'Cancelled'),
    ], compute='_compute_state', store=True)
    limit_display = fields.Char('Limits', compute='_compute_limit_display')

    # related, stored for reporting / trend charts
    product_id = fields.Many2one(related='check_id.product_id', store=True)
    lot_id = fields.Many2one(related='check_id.lot_id', store=True)
    check_type = fields.Selection(related='check_id.check_type', store=True)
    check_date = fields.Datetime(related='check_id.create_date', store=True, string='Check Date')

    @api.depends('test_type', 'has_min', 'min_value', 'has_max', 'max_value',
                 'measured_value', 'value_entered', 'result_select', 'result_text', 'check_id.state')
    def _compute_state(self):
        """Judge the line against its limits: pending until a result is entered, then pass or fail.

        Every line of a cancelled check is cancelled.
        """
        for line in self:
            if line.check_id.state == 'cancel':
                line.state = 'cancel'
            elif line.test_type == 'numeric':
                if not line.value_entered:
                    line.state = 'pending'
                elif ((line.has_min and line.measured_value < line.min_value)
                      or (line.has_max and line.measured_value > line.max_value)):
                    line.state = 'fail'
                else:
                    line.state = 'pass'
            elif line.test_type == 'pass_fail':
                line.state = line.result_select or 'pending'
            else:
                # text: the analyst writes the observation and judges it Pass or Fail
                line.state = line.result_select if line.result_text and line.result_select else 'pending'

    def _fp_check_results_entered(self):
        """Refuse validation while a line lacks what its test type needs."""
        problems = []
        for line in self.filtered(lambda l: l.state == 'pending'):
            if line.test_type == 'numeric':
                need = self.env._("enter the result")
            elif line.test_type == 'pass_fail':
                need = self.env._("choose Pass or Fail")
            else:
                missing = []
                if not line.result_text:
                    missing.append(self.env._("write the observation"))
                if not line.result_select:
                    missing.append(self.env._("choose Pass or Fail"))
                need = self.env._(" and ").join(missing)
            problems.append(f"{line.name}: {need}")
        if problems:
            raise UserError(self.env._("Complete the results before validating:\n%s", '\n'.join(problems)))

    @api.depends('test_type', 'has_min', 'min_value', 'has_max', 'max_value', 'unit')
    def _compute_limit_display(self):
        """Format the limits of a numeric line as 'min .. max unit'."""
        for line in self:
            if line.test_type != 'numeric':
                line.limit_display = False
                continue
            parts = []
            if line.has_min:
                parts.append(f"{line.min_value:g}")
            else:
                parts.append('-')
            parts.append('..')
            parts.append(f"{line.max_value:g}" if line.has_max else '-')
            line.limit_display = ' '.join(parts) + (f" {line.unit}" if line.unit else '')

    @api.model_create_multi
    def create(self, vals_list):
        """Create lines; entering a result marks it as entered and stamps analyst and time."""
        for vals in vals_list:
            if 'measured_value' in vals and 'value_entered' not in vals:
                vals['value_entered'] = True
            if any(k in vals for k in ('measured_value', 'result_select', 'result_text')):
                self._fill_lab_defaults(vals)
        return super().create(vals_list)

    def write(self, vals):
        """Write results; stamp analyst and time and refuse changes once the check is validated."""
        if 'measured_value' in vals and 'value_entered' not in vals:
            vals['value_entered'] = True
        if any(k in vals for k in ('measured_value', 'result_select', 'result_text')):
            self._fill_lab_defaults(vals)
            if not self.env.context.get('fp_oos_retest') and self.check_id.filtered(
                    lambda c: c.state in ('pass', 'fail', 'cancel')):
                raise UserError(self.env._("Results of a validated check cannot be changed. Reopen it first."))
        return super().write(vals)

    def _fill_lab_defaults(self, vals):
        """Default the analyst and the tested date when a result is entered."""
        vals.setdefault('analyst_id', self.env.user.id)
        vals.setdefault('tested_date', fields.Datetime.now())

    @api.onchange('measured_value')
    def _onchange_measured_value(self):
        """Mark the numeric result as entered as soon as a value is typed."""
        self.value_entered = True

    @api.constrains('has_min', 'has_max', 'min_value', 'max_value', 'test_type')
    def _check_limits(self):
        """Make sure the minimum is not greater than the maximum."""
        for line in self:
            if (line.test_type == 'numeric' and line.has_min and line.has_max
                    and line.min_value > line.max_value):
                raise ValidationError(
                    self.env._("Parameter '%s': minimum is greater than maximum.", line.name))
