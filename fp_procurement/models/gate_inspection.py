from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError




class ResCompany(models.Model):
    _inherit = 'res.company'

    fp_gate_entry_enabled = fields.Boolean(
        string='Gate Entry', default=True,
        help='Vehicles are registered, inspected and weighed at the gate, and a purchase order needs a gate entry '
             'with a passed inspection before its goods are received. Switch it off when the goods come from close '
             'by: there are then no gate entries, vehicle inspections or weighbridge tickets, and animal and '
             'carcass intakes start from the purchase order.')

    def write(self, vals):
        if vals.get('fp_gate_entry_enabled') is False:
            for company in self.filtered('fp_gate_entry_enabled'):
                company._fp_check_no_open_gate_records()
        return super().write(vals)

    def _fp_check_no_open_gate_records(self):
        """Gate entries leave the menus when they are switched off: nothing may be left unfinished there."""
        self.ensure_one()
        env = self.env(su=True)
        records = (
            env['fp.quality.check'].search([
                ('company_id', '=', self.id), ('check_type', '=', 'vehicle'), ('state', 'in', ('draft', 'in_progress'))]),
            env['weighbridge.ticket'].search([
                ('gate_entry_id.company_id', '=', self.id), ('state', 'in', ('draft', 'weighed'))]),
            env['gate.entry'].search([
                ('company_id', '=', self.id), ('state', 'in', ('expected', 'entered', 'weighing'))]),
        )
        names = [name for group in records for name in group.mapped('name')]
        if names:
            raise UserError(_(
                'Gate entry cannot be switched off for %(company)s while gate entries, vehicle inspections or '
                'weighbridge tickets are still open: %(names)s%(more)s. Finish or cancel them first.',
                company=self.display_name, names=', '.join(names[:10]), more='...' if len(names) > 10 else ''))


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    fp_gate_entry_enabled = fields.Boolean(
        related='company_id.fp_gate_entry_enabled', readonly=False)


class FpQcParameter(models.Model):
    _inherit = 'fp.qc.parameter'

    is_vehicle_inspection = fields.Boolean(
        string='Vehicle Inspection',
        help='A condition of the vehicle & container inspection of a gate entry. It is offered on vehicle '
             'inspection specifications and templates only, and not on product ones.')


class FpQualitySpec(models.Model):
    _inherit = 'fp.quality.spec'

    spec_type = fields.Selection(
        selection_add=[('vehicle', 'Vehicle & Container Inspection')], ondelete={'vehicle': 'set null'})
    product_id = fields.Many2one(required=False)  # a vehicle inspection has no product


FAILURES_BEFORE_WIZARD = 2   # the 2nd failed inspection in a row asks what to do
FAILURES_BEFORE_SUSPENSION = 3   # the 3rd suspends the vendor straight away


class ResPartner(models.Model):
    _inherit = 'res.partner'

    fp_vehicle_reset_check_id = fields.Integer(
        copy=False, help='Failed vehicle inspections up to this QC check no longer count against the vendor '
                         '(set when the vendor was suspended).')

    def _fp_vehicle_failed_checks(self):
        """The failed vehicle & container inspections of the vendor in a row: since its last passed
        inspection, and since it was last suspended."""
        self.ensure_one()
        checks = self.env['fp.quality.check'].sudo().search([
            ('gate_entry_id.partner_id', '=', self.id), ('check_type', '=', 'vehicle'),
            ('state', 'in', ('pass', 'fail')), ('id', '>', self.fp_vehicle_reset_check_id),
        ], order='id')
        failed = self.env['fp.quality.check']
        for check in checks:
            failed = failed | check if check.state == 'fail' else self.env['fp.quality.check']
        return failed

    def _fp_suspend_for_vehicle_inspections(self, reason, failed_checks=None):
        """Remove the vendor's approval, cancel the purchases of the failed entries and leave a pinned
        note saying why."""
        self.ensure_one()
        failed_checks = self._fp_vehicle_failed_checks() if failed_checks is None else failed_checks
        cancelled = self.env['gate.entry']._fp_cancel_purchases(failed_checks.gate_entry_id)
        approvals = self.env['vendor.approval'].sudo().search(
            [('partner_id', '=', self.id), ('state', '!=', 'suspended')])
        for approval in approvals:
            old_state = approval.state
            approval.write({'state': 'suspended'})
            self.env['arrival.hooks'].log_change(approval, 'state', old_state, 'suspended', reason)
        body = _('Vendor %(vendor)s is suspended due to %(reason)s', vendor=self.display_name, reason=reason)
        if cancelled:
            body = Markup('%s<br/>%s') % (body, Markup('<br/>').join(cancelled))
        for record in [self, *approvals]:
            message = record.sudo().message_post(body=body, message_type='comment', subtype_xmlid='mail.mt_note')
            message.pinned_at = fields.Datetime.now()  # the sticky note
        last = self.env['fp.quality.check'].sudo().search(
            [('check_type', '=', 'vehicle')], order='id desc', limit=1)
        self.sudo().fp_vehicle_reset_check_id = last.id


class FpQualityTestTemplate(models.Model):
    _inherit = 'fp.quality.test.template'

    check_type = fields.Selection(
        selection_add=[('vehicle', 'Vehicle & Container Inspection')], ondelete={'vehicle': 'set receipt'})


class FpQualityCheck(models.Model):
    """The vehicle & container inspection of a gate entry is a QC check of the base module, with no product."""
    _inherit = 'fp.quality.check'

    check_type = fields.Selection(
        selection_add=[('vehicle', 'Vehicle & Container Inspection')], ondelete={'vehicle': 'set default'})
    product_id = fields.Many2one(required=False)  # a vehicle inspection has no product
    gate_entry_id = fields.Many2one(
        'gate.entry', string='Gate Entry', copy=False, index='btree_not_null', ondelete='cascade')

    def action_replace_template(self):
        """Rebuild the checklist from the template now chosen on the inspection.
        Results already entered are removed, and the gate entry follows the new template."""
        for check in self:
            if check.state not in ('draft', 'in_progress'):
                raise UserError(_('The template of a finished inspection cannot be replaced.'))
            if not check.template_id.line_ids:
                raise UserError(_('Choose a vehicle inspection template that has tests first.'))
            check.write({'line_ids': [(5, 0, 0)], 'spec_id': False})
            check._generate_lines()
            if check.state == 'in_progress':
                check.state = 'draft'
            if check.gate_entry_id:
                check.gate_entry_id.inspection_template_id = check.template_id
        return True

    @api.depends('lot_id', 'picking_id', 'product_id', 'gate_entry_id', 'livestock_intake_id', 'carcass_id')
    def _compute_lot_ids(self):
        """A vehicle inspection or an animal health check covers no lot (and the gate guard and the inspector
        may not read lots)."""
        gate_checks = self.filtered(lambda c: c.gate_entry_id or c.livestock_intake_id or c.carcass_id)
        for check in gate_checks.sudo():
            check.lot_ids = False
            check.lot_names = False
        super(FpQualityCheck, self - gate_checks)._compute_lot_ids()

    retry_entry_id = fields.Many2one(
        'gate.entry', string='New Gate Entry', copy=False, readonly=True, ondelete='set null',
        help='The gate entry created for another try after this inspection failed.')

    def action_view_retry_entry(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': 'gate.entry', 'res_id': self.retry_entry_id.id,
                'view_mode': 'form'}

    def _fp_vehicle_failure_details(self):
        """Readable list of failed inspections: entry, vehicle and the failed conditions."""
        return '; '.join(
            '%s (%s): %s' % (c.gate_entry_id.name, c.gate_entry_id.vehicle_number or '-',
                             ', '.join(c.line_ids.filtered(lambda l: l.state == 'fail').mapped('name')))
            for c in self)

    def action_validate(self):
        res = super().action_validate()
        if len(self) == 1 and self.state == 'fail' and self.gate_entry_id.partner_id:
            partner = self.gate_entry_id.partner_id
            approved = self.env['vendor.approval'].sudo().search_count(
                [('partner_id', '=', partner.id), ('state', '=', 'approved')])
            if approved and len(partner._fp_vehicle_failed_checks()) == FAILURES_BEFORE_WIZARD:
                # second failure in a row: ask whether to let the vendor send another vehicle, or to stop buying
                wizard = self.env['vendor.inspection.failure.wizard'].create({
                    'partner_id': partner.id, 'gate_entry_id': self.gate_entry_id.id})
                return {
                    'type': 'ir.actions.act_window', 'name': _('Repeated Failed Vehicle Inspection'),
                    'res_model': 'vendor.inspection.failure.wizard', 'res_id': wizard.id,
                    'view_mode': 'form', 'target': 'new',
                }
        return res

    def _on_fail(self, failed_lines):
        """A failed vehicle inspection holds the gate entry, raises the NCR and opens the CAPA."""
        self.ensure_one()
        if not self.gate_entry_id:
            return super()._on_fail(failed_lines)
        gate = self.gate_entry_id
        note = _(
            'Vehicle & container inspection %(check)s of gate entry %(entry)s (%(vehicle)s) failed: %(params)s',
            check=self.name, entry=gate.name, vehicle=gate.vehicle_number or '-',
            params=', '.join(failed_lines.mapped('name')))
        # the entry is on hold; the hold, NCR and CAPA of the base module are the records (no arrival NCR note)
        gate.sudo().on_hold = True
        gate.message_post(body=note)
        hold = self.env['fp.hold'].create_hold(
            reason_code='vehicle_inspection_failed', source_module='fp_procurement', note=note, target=gate)
        ncr = hold.ncr_id
        if ncr:
            rank = {'minor': 0, 'major': 1, 'critical': 2}
            ncr.sudo().write({
                'severity': max(failed_lines.mapped('defect_class') or ['major'], key=rank.get),
                'source_model': self._name, 'source_res_id': self.id,
            })
            if hold.reason_id.creates_capa:  # the reason decides whether a CAPA is raised
                self._fp_open_capa(ncr, failed_lines)
        self.write({'hold_ids': [(4, hold.id)], 'ncr_id': ncr.id})
        self.env['fp.alert'].notify('qc_failed', self)
        partner = gate.partner_id
        if partner and len(partner._fp_vehicle_failed_checks()) >= FAILURES_BEFORE_SUSPENSION:
            failed = partner._fp_vehicle_failed_checks()
            partner._fp_suspend_for_vehicle_inspections(
                _('%(count)s failed vehicle & container inspections in a row: %(details)s',
                  count=len(failed), details=failed._fp_vehicle_failure_details()), failed)
        if gate.state not in ('exited', 'cancelled', 'refused'):
            # the vehicle does not meet the conditions: it is not let in
            gate.action_refuse_entry(reason=_('Vehicle & container inspection %(check)s failed: %(params)s',
                                              check=self.name, params=', '.join(failed_lines.mapped('name'))))
        if partner and len(partner._fp_vehicle_failed_checks()) == 1:
            # first failure: the vendor may try again, so the new entry (same vehicle and driver, inspection ready)
            # is made once this one is refused and no longer open
            gate._fp_create_retry_entry()

    def _on_pass(self):
        """A vehicle inspection that passes on a new try puts right the failed ones before it."""
        super()._on_pass()
        if self.gate_entry_id and self.check_type == 'vehicle':
            self._fp_close_earlier_failures()

    def _fp_close_earlier_failures(self):
        """Close the NCR, CAPA and hold of the failed inspections of the vendor in a row before this one,
        and release their gate entries."""
        self.ensure_one()
        partner = self.gate_entry_id.partner_id
        if not partner:
            return
        history = self.sudo().search([
            ('gate_entry_id.partner_id', '=', partner.id), ('check_type', '=', 'vehicle'),
            ('state', 'in', ('pass', 'fail')), ('id', '>', partner.fp_vehicle_reset_check_id),
            ('id', '<', self.id)], order='id desc')
        failed = self.browse()
        for check in history:
            if check.state != 'fail':
                break  # a pass before: what is older was put right then
            failed |= check
        reason = _('Vehicle & container inspection %s passed on the next try.', self.name)
        closed = []
        for check in failed:
            capas = self.env['fp.capa'].sudo().search(
                [('ncr_id', '=', check.ncr_id.id), ('state', 'not in', ('closed', 'cancel'))]) \
                if check.ncr_id else self.env['fp.capa']
            if capas:
                capas._fp_auto_close(reason)
                closed.append(_('CAPA %s', ', '.join(capas.mapped('name'))))
            if check.ncr_id and check.ncr_id.state != 'closed':
                check.ncr_id.sudo().action_close(reason, hold_decision='release')  # releases its hold too
                closed.append(_('NCR %s', check.ncr_id.name))
            gate = check.gate_entry_id.sudo()
            gate.on_hold = False
            gate.ncr_ids.filtered(lambda n: n.state != 'closed').action_close()
            check.message_post(body=_('Closed automatically: %s', reason))
        if closed:
            self.message_post(body=_('Closed automatically after this pass: %s.', '; '.join(closed)))

    def _fp_open_capa(self, ncr, failed_lines):
        """Raise the CAPA of a failed vehicle inspection and start the NCR review."""
        self.ensure_one()
        ncr._fp_complete_capa({
            'check_id': self.id,
            'partner_id': self.gate_entry_id.partner_id.id,
            'corrective_action': _(
                'Decide with the supplier or carrier what happens to the load (reject, return or accept '
                'after correction), and make sure the vehicle or container meets: %s.',
                ', '.join(failed_lines.mapped('name'))),
        })


class GateEntry(models.Model):
    _inherit = 'gate.entry'

    def _default_inspection_template(self):
        """The latest vehicle template with tests."""
        return self.env['fp.quality.test.template'].search(
            [('check_type', '=', 'vehicle'), ('line_ids', '!=', False)], order='id desc', limit=1)

    inspection_template_id = fields.Many2one(
        'fp.quality.test.template', string='Inspection Template', domain=[('check_type', '=', 'vehicle')],
        default=_default_inspection_template, tracking=True, copy=False,
        help='The checklist of the vehicle & container inspection. It starts as the latest vehicle template and '
             'can be changed. Leave it empty to use the latest vehicle template at the time of the inspection.')

    fp_gate_entry_enabled = fields.Boolean(related='company_id.fp_gate_entry_enabled')
    inspection_skipped = fields.Boolean(
        copy=False, help='The vehicle was let in without a vehicle & container inspection, on purpose.')
    inspection_count = fields.Integer(compute='_compute_inspection_count')

    @api.depends('inspection_ids')
    def _compute_inspection_count(self):
        data = self.env['fp.quality.check']._read_group(
            [('gate_entry_id', 'in', self.ids)], ['gate_entry_id'], ['__count'])
        counts = {entry.id: count for entry, count in data}
        for rec in self:
            rec.inspection_count = counts.get(rec.id, 0)

    @api.model_create_multi
    def create(self, vals_list):
        entries = super().create(vals_list)
        if not all(entries.sudo().company_id.mapped('fp_gate_entry_enabled')):
            raise UserError(_('Switch on Gate entry in the settings to create gate entries.'))
        return entries

    def _fp_is_inspected(self):
        """The vehicle inspection passed, or the vehicle was let in without one on purpose."""
        self.ensure_one()
        return bool(self.inspection_skipped or self.inspection_ids.filtered(lambda c: c.state == 'pass'))

    def _fp_inspection_template(self):
        """The template the inspection of this entry uses: the chosen one, else the newest vehicle template."""
        self.ensure_one()
        return self.inspection_template_id or self.env['fp.quality.test.template'].search(
            [('check_type', '=', 'vehicle'), ('line_ids', '!=', False)], order='id desc', limit=1)

    def action_mark_entered(self):
        if not self.env.context.get('fp_skip_vehicle_inspection'):
            unused = self.filtered(lambda r: not r.fp_gate_entry_enabled)
            if unused:  # the company does not use gate entries
                res = unused.with_context(fp_skip_vehicle_inspection=True).action_mark_entered()
                others = self - unused
                return others.action_mark_entered() if others else res
        if (len(self) == 1 and self.state == 'expected' and not self.env.context.get('fp_skip_vehicle_inspection')
                and not self._fp_inspection_template().line_ids):
            # nothing to inspect the vehicle with: ask whether to go on without, or to make the checklist
            wizard = self.env['gate.inspection.wizard'].create({'gate_entry_id': self.id})
            return {
                'type': 'ir.actions.act_window', 'name': _('No Vehicle Inspection Template'),
                'res_model': 'gate.inspection.wizard', 'res_id': wizard.id, 'view_mode': 'form', 'target': 'new',
            }
        res = super().action_mark_entered()
        if self.env.context.get('fp_skip_vehicle_inspection'):
            self.inspection_skipped = True
            return res
        for rec in self.filtered(lambda r: not r.inspection_ids.filtered(lambda c: c.state in ('draft', 'in_progress', 'pass'))):
            rec._fp_create_inspection(silent=True)  # the vehicle is inspected as soon as it arrives
        return res

    @api.model
    def _fp_cancel_purchases(self, entries):
        """Cancel the purchase orders of the gate entries with their receipts, draft vendor bills and open
        weighbridge tickets. What is already received or posted is left alone. Returns what was done."""
        done = []
        for order in entries.purchase_id.sudo():
            if order.state == 'cancel':
                continue
            receipts = order.picking_ids.filtered(lambda p: p.state != 'cancel')
            bills = order.invoice_ids.filtered(lambda m: m.state != 'cancel')
            blockers = receipts.filtered(lambda p: p.state == 'done') or bills.filtered(lambda m: m.state == 'posted')
            if order.state == 'done' or blockers:
                done.append(_('Purchase order %(po)s was not cancelled: %(why)s.', po=order.name, why=_(
                    'goods are already received or a bill is posted (%s)', ', '.join(blockers.mapped('name'))
                    if blockers else order.name)))
                continue
            try:
                with self.env.cr.savepoint():
                    receipts.action_cancel()
                    bills.button_cancel()
                    order.message_post(body=_('Cancelled: the vendor was suspended after repeated failed vehicle '
                                              '& container inspections.'))
                    order.button_cancel()
            except UserError as error:
                done.append(_('Purchase order %(po)s could not be cancelled: %(error)s', po=order.name, error=error))
                continue
            done.append(_('Purchase order %(po)s cancelled with receipt(s) %(receipts)s and bill(s) %(bills)s.',
                          po=order.name, receipts=', '.join(receipts.mapped('name')) or '-',
                          bills=', '.join(bills.mapped('name')) or '-'))
        # a receipt linked straight to the gate entry, and the tickets still open
        loose = entries.picking_id.sudo().filtered(lambda p: p.state not in ('done', 'cancel'))
        if loose:
            loose.action_cancel()
            done.append(_('Receipt(s) %s cancelled.', ', '.join(loose.mapped('name'))))
        tickets = entries.ticket_ids.sudo().filtered(lambda t: t.state in ('draft', 'weighed'))
        if tickets:
            tickets.action_cancel()
            done.append(_('Weighbridge ticket(s) %s cancelled.', ', '.join(tickets.mapped('name'))))
        return done

    def _fp_create_retry_entry(self):
        """A new gate entry for the same vendor, vehicle and driver after a failed inspection, with its vehicle &
        container inspection ready, so nothing has to be typed again."""
        self.ensure_one()
        entry = self.create({
            'partner_id': self.partner_id.id, 'vehicle_number': self.vehicle_number,
            'vehicle_type': self.vehicle_type, 'driver_name': self.driver_name, 'transporter': self.transporter,
            'purchase_id': self.purchase_id.id, 'picking_id': self.picking_id.id,
            'inspection_template_id': self.inspection_template_id.id or self._default_inspection_template().id,
            'remarks': _('New entry after the failed vehicle inspection of %s.', self.name),
        })
        entry._fp_create_inspection(silent=True)
        failed = self.sudo().inspection_ids.filtered(lambda c: c.state == 'fail')
        failed[:1].retry_entry_id = entry  # the newest failed inspection shows the new entry
        self.message_post(body=_('A new gate entry %s was created for another try.', entry.name))
        return entry

    def _fp_check_inspection_done(self):
        """A vehicle inspection that was started must be passed before the vehicle goes on the weighbridge.
        An entry with no inspection (skipped on purpose) is not stopped, nor any entry of a company that does not
        use gate entries."""
        for rec in self.filtered('fp_gate_entry_enabled'):
            inspections = rec.inspection_ids.filtered(lambda c: c.state != 'cancel')
            if not inspections:
                # no inspection: fine only when it was skipped on purpose, or there is nothing to inspect with
                if rec.inspection_skipped or not rec._fp_inspection_template().line_ids:
                    continue
                raise UserError(_(
                    'Do the vehicle & container inspection of %s before weighing: use the Vehicle & Container '
                    'Inspection button, and pass it.', rec.name))
            latest = inspections.sorted('id')[-1]
            if latest.state != 'pass':
                raise UserError(_(
                    'Complete the vehicle & container inspection %(check)s of %(entry)s before weighing '
                    '(it is %(state)s).',
                    check=latest.name, entry=rec.name,
                    state=dict(latest._fields['state'].selection)[latest.state]))

    def action_cancel(self):
        res = super().action_cancel()
        self._fp_cancel_open_work()
        return res

    def action_refuse_entry(self, reason=None):
        res = super().action_refuse_entry(reason=reason)
        self.filtered(lambda r: r.state == 'refused')._fp_cancel_open_work()
        return res

    def _fp_cancel_open_work(self):
        """The vehicle is not coming in: its inspection and weighbridge tickets that are not done go with it."""
        entries = self.sudo()
        entries.inspection_ids.filtered(lambda c: c.state in ('draft', 'in_progress')).action_cancel()
        entries.ticket_ids.filtered(lambda t: t.state in ('draft', 'weighed')).action_cancel()

    def action_send_to_weighing(self):
        self._fp_check_inspection_done()
        return super().action_send_to_weighing()

    def action_view_inspections(self):
        self.ensure_one()
        action = {
            'type': 'ir.actions.act_window', 'name': _('Vehicle & Container Inspection'),
            'res_model': 'fp.quality.check', 'domain': [('gate_entry_id', '=', self.id)],
            'view_mode': 'list,form',
        }
        if self.inspection_count == 1:
            action.update(view_mode='form', res_id=self.inspection_ids.id)
        return action

    def action_create_inspection(self):
        """Start a vehicle & container inspection by hand and open it."""
        self.ensure_one()
        self._fp_create_inspection()
        return self.action_view_inspections()

    def _fp_create_inspection(self, silent=False):
        """Create the inspection with the template of the entry (else the latest vehicle template).
        When ``silent``, an entry without any usable template is skipped instead of refused."""
        self.ensure_one()
        if not self.fp_gate_entry_enabled:
            if silent:
                return self.env['fp.quality.check']
            raise UserError(_('Switch on Gate entry in the settings to inspect vehicles.'))
        # the latest vehicle template wins: the default one, or one made from a vehicle specification
        template = self._fp_inspection_template()
        if not template.line_ids:
            if silent:
                return self.env['fp.quality.check']
            raise UserError(_('The "Vehicle & Container Inspection" QC template has no tests. '
                              'Add them in Quality Control > QC Templates.'))
        # no inherited defaults (the form of a gate entry opened from a purchase order carries default_picking_id):
        # a vehicle inspection belongs to the gate entry, never to a receipt
        clean = {k: v for k, v in self.env.context.items() if not k.startswith('default_')}
        return self.env['fp.quality.check'].with_context(clean).create({
            'check_type': 'vehicle',
            'gate_entry_id': self.id,
            'template_id': template.id,
            'origin': '%s - %s' % (self.name, self.vehicle_number) if self.vehicle_number else self.name,
            'blocking': False,
            'company_id': self.company_id.id,
        })


class WeighbridgeTicket(models.Model):
    _inherit = 'weighbridge.ticket'

    @api.model_create_multi
    def create(self, vals_list):
        tickets = super().create(vals_list)
        if not all(tickets.sudo().gate_entry_id.company_id.mapped('fp_gate_entry_enabled')):
            raise UserError(_('Switch on Gate entry in the settings to create weighbridge tickets.'))
        tickets.gate_entry_id._fp_check_inspection_done()  # weighing needs the vehicle inspection done
        return tickets
