from odoo import Command, _, api, fields, models
from odoo.exceptions import UserError


class PurchaseOrder(models.Model):
    _inherit = 'purchase.order'

    # RFQs and purchase orders are the same model, so one domain covers both: only vendors with a valid
    # vendor approval (res.partner.vendor_approved) can be picked. It filters the dropdown only; it is not
    # enforced on records that already exist or are created from code.
    partner_id = fields.Many2one(domain="[('vendor_approved', '=', True)]")

    gate_entry_ids = fields.One2many(
        comodel_name='gate.entry',
        inverse_name='purchase_id',
        string='Gate Entries',
    )
    gate_entry_count = fields.Integer(
        string='Gate Entry Count',
        compute='_compute_gate_entry_count',
        compute_sudo=True,  # a purchasing user may open the order without having access to the gate entries
    )

    # The animals and carcasses of an order are taken in from the order itself, with or without gate entries.
    # Read with sudo: a purchasing user may open the order without having access to the intakes.
    fp_gate_entry_enabled = fields.Boolean(related='company_id.fp_gate_entry_enabled')
    fp_livestock_intake_ids = fields.One2many('livestock.intake', 'purchase_id', string='Animal Intakes')
    fp_carcass_ids = fields.One2many('carcass.intake', 'purchase_id', string='Carcasses')
    fp_livestock_intake_count = fields.Integer(compute='_compute_fp_intakes', compute_sudo=True)
    fp_carcass_count = fields.Integer(compute='_compute_fp_intakes', compute_sudo=True)
    fp_can_create_livestock = fields.Boolean(compute='_compute_fp_intakes', compute_sudo=True)
    fp_can_create_carcass = fields.Boolean(compute='_compute_fp_intakes', compute_sudo=True)
    fp_can_create_gate_entry = fields.Boolean(compute='_compute_fp_can_create_gate_entry', compute_sudo=True)
    fp_carcass_not_needed = fields.Boolean(
        string='Received Without Carcass', copy=False, readonly=True,
        help='Asked when the meat of the order was received: no carcass inspection was needed.')
    fp_no_carcass_product_ids = fields.Many2many(
        'product.product', 'purchase_order_no_carcass_product_rel', string='Meat Received Without Carcass',
        copy=False, readonly=True, help='The meat for which no carcass was wanted when the order was received.')

    @api.depends('state', 'company_id.fp_gate_entry_enabled', 'company_id.fp_livestock_enabled',
                 'company_id.fp_carcass_enabled', 'order_line.product_id.fp_is_animal',
                 'order_line.product_id.fp_is_meat', 'order_line.product_qty', 'fp_livestock_intake_ids.state',
                 'fp_livestock_intake_ids.line_weight_total', 'fp_carcass_ids.state', 'fp_carcass_ids.hot_weight',
                 'fp_carcass_ids.cold_weight',
                 'fp_carcass_ids.livestock_intake_id', 'fp_carcass_ids.product_id', 'gate_entry_ids.state', 'gate_entry_ids.inspection_skipped',
                 'gate_entry_ids.inspection_ids.state', 'gate_entry_ids.livestock_intake_ids.state',
                 'gate_entry_ids.carcass_ids.state', 'fp_carcass_not_needed', 'fp_no_carcass_product_ids',
                 'picking_ids.state', 'picking_ids.backorder_id')
    def _compute_fp_intakes(self):
        for order in self:
            company, products = order.company_id, order.order_line.product_id
            intakes = order.fp_livestock_intake_ids.filtered(lambda i: i.state != 'cancel')
            carcasses = order.fp_carcass_ids.filtered(lambda c: c.state != 'cancel')
            order.fp_livestock_intake_count = len(intakes)
            order.fp_carcass_count = len(carcasses)
            confirmed, gate = order.state in ('purchase', 'done'), company.fp_gate_entry_enabled
            order.fp_can_create_livestock = bool(
                confirmed and company.fp_livestock_enabled and any(products.mapped('fp_is_animal'))
                and order._fp_animals_to_come()
                and (order._fp_entry_without_livestock() if gate else not intakes or (
                    order._fp_by_weight(products.filtered('fp_is_animal'))
                    and all(i.state in ('inspected', 'done') for i in intakes))))
            # the carcasses of the animals come from their intake: only bought meat is entered here
            # Once it is said which meat needs one, it is not offered again
            order.fp_can_create_carcass = bool(
                confirmed and company.fp_carcass_enabled and (order._fp_meat_to_ask() or order._fp_meat_to_come())
                and (not gate or order._fp_entry_without_carcass()))

    @api.depends('state', 'company_id.fp_gate_entry_enabled', 'gate_entry_ids.state', 'gate_entry_ids.picking_id',
                 'picking_ids.state', 'picking_ids.backorder_id')
    def _compute_fp_can_create_gate_entry(self):
        """The vehicles of an order are entered once. Again only when none of them came in (refused or cancelled), or
        when the rest of the goods still has to come (a backorder without a vehicle)."""
        for order in self:
            vehicles = order.gate_entry_ids.filtered(lambda e: e.state not in ('cancelled', 'refused'))
            backorders = order._fp_open_backorders()
            for_rest = vehicles.filtered(lambda e: e.picking_id in backorders or (
                not e.picking_id and e.create_date >= min(backorders.mapped('create_date')))) if backorders else vehicles
            order.fp_can_create_gate_entry = bool(
                order.state in ('purchase', 'done') and order.company_id.fp_gate_entry_enabled and not for_rest)

    def _fp_open_backorders(self):
        """The receipts of the goods that did not come with the earlier ones."""
        return self.sudo().picking_ids.filtered(
            lambda p: p.picking_type_code == 'incoming' and p.backorder_id and p.state not in ('done', 'cancel'))

    def _fp_entry_without_livestock(self):
        """The first vehicle of the order that arrived (weighed) and has no animal intake yet."""
        return self.sudo().gate_entry_ids.sorted('id').filtered(
            lambda e: e.state in ('weighing', 'exited')
            and not e.livestock_intake_ids.filtered(lambda i: i.state != 'cancel'))[:1]

    def _fp_entry_without_carcass(self):
        """The first vehicle of the order that is let in (inspected) and has no carcass yet. While a meat of the
        order has no carcass, else the last vehicle let in: it can bring several kinds of meat."""
        let_in = self.sudo().gate_entry_ids.sorted('id').filtered(
            lambda e: e.state in ('weighing', 'exited') or (e.state == 'entered' and e._fp_is_inspected()))
        empty = let_in.filtered(
            lambda e: not e.carcass_ids.filtered(lambda c: c.state != 'cancel' and not c.livestock_intake_id))
        return empty[:1] or (let_in[-1:] if self._fp_meat_to_ask() else let_in.browse())

    def _fp_meat_without_carcass(self):
        """The meat products of the order that have no carcass record yet: each needs its own inspection."""
        return self.sudo().order_line.product_id.filtered('fp_is_meat') - self._fp_bought_carcasses().product_id

    def _fp_meat_to_ask(self):
        """The same, without the meat for which was answered that no carcass is needed."""
        if self.fp_carcass_not_needed:
            return self.env['product.product']
        return self._fp_meat_without_carcass() - self.sudo().fp_no_carcass_product_ids

    def _fp_carcass_question(self, before_receipt=False):
        """The wizard about the meat that has no carcass yet: one question for one product, a list to tick for
        several of them."""
        self.ensure_one()
        entry = self._fp_entry_without_carcass() if self.sudo().company_id.fp_gate_entry_enabled \
            else self.env['gate.entry']
        meats = self._fp_meat_to_ask()
        wizard = self.env['purchase.carcass.wizard'].create({
            'purchase_id': self.id, 'before_receipt': before_receipt,
            'line_ids': [fields.Command.create({
                'product_id': meat.id,
                'quantity': sum(line.product_uom_id._compute_quantity(line.product_qty, meat.uom_id)
                                for line in self.sudo().order_line if line.product_id == meat),
                'hot_weight': self._fp_expected_weight(meat, entry),
            }) for meat in meats] if len(meats) > 1 else [],
        })
        return {
            'name': _('Carcass Inspection'), 'type': 'ir.actions.act_window', 'res_model': wizard._name,
            'res_id': wizard.id, 'view_mode': 'form', 'target': 'new',
        }

    def _fp_bought_carcasses(self):
        """The carcasses bought as meat on the order (not the ones that come from its live animals)."""
        return self.sudo().fp_carcass_ids.filtered(lambda c: c.state != 'cancel' and not c.livestock_intake_id)

    def _fp_intake_action(self, name, model, records, **defaults):
        """Open the records of the order (its form for one, a list for several), or a new one when there is none."""
        self.ensure_one()
        action = {
            'type': 'ir.actions.act_window', 'name': name, 'res_model': model, 'view_mode': 'form', 'target': 'current',
            'context': {'default_purchase_id': self.id, 'default_partner_id': self.partner_id.id,
                        'default_company_id': self.company_id.id, **defaults},
        }
        if len(records) == 1:
            action['res_id'] = records.id
        elif records:
            action.update(view_mode='list,form', domain=[('id', 'in', records.ids)])
        return action

    def action_fp_view_livestock(self):
        return self._fp_intake_action(_('Animal Intake'), 'livestock.intake',
                                      self.fp_livestock_intake_ids.filtered(lambda i: i.state != 'cancel'))

    def action_fp_view_carcasses(self):
        return self._fp_intake_action(_('Carcasses'), 'carcass.intake',
                                      self.fp_carcass_ids.filtered(lambda c: c.state != 'cancel'))

    def action_fp_create_livestock(self):
        self.ensure_one()
        if not self.fp_can_create_livestock:
            raise UserError(_('An animal intake cannot be created from %s: it needs a confirmed order with a live '
                              'animal product and no animal intake yet, Livestock intake on in the settings and, '
                              'when gate entries are used, a vehicle that is being weighed or has left.', self.name))
        for animal in self.order_line.product_id.filtered('fp_is_animal'):  # each needs a health check
            self.env['fp.quality.test.template']._fp_require_intake_template('livestock', animal)
        entry = self._fp_entry_without_livestock() if self.fp_gate_entry_enabled else self.env['gate.entry']
        return self._fp_intake_action(_('Animal Intake'), 'livestock.intake', self.env['livestock.intake'],
                                      default_gate_entry_id=entry.id)

    def _fp_expected_weight(self, product, entry):
        """The weight a new record of this product starts with: of the vehicle when it brought nothing else, else what
        was ordered and has no record yet. It is corrected to the real weight."""
        if not self._fp_by_weight(product):
            return 0.0
        if entry and self._fp_goods() == product and entry.sudo().latest_net_weight:
            taken = sum(c.cold_weight or c.hot_weight for c in entry.sudo().carcass_ids if c.state != 'cancel')
            return max(entry.sudo().latest_net_weight - taken, 0.0)
        if product in self._fp_meat_to_come():
            return sum(self._fp_to_kg(m.product_uom_qty, m.product_uom) for m in self._fp_open_backorders().move_ids
                       if m.product_id == product and m.state not in ('done', 'cancel'))
        return self._fp_remaining_weight(product)

    def _fp_remaining_weight(self, product):
        """The ordered weight that is not on an animal intake or carcass of the order yet (0 within the tolerance)."""
        recorded = self._fp_bought_carcasses().filtered(lambda c: c.product_id == product) \
            or self._fp_counted_intakes().line_ids.filtered(lambda l: l.product_id == product)
        ordered, taken = self._fp_ordered_weight(product), (self._fp_weighed(product) or 0.0) if recorded else 0.0
        margin = ordered * self.env['livestock.intake']._weight_tolerance() / 100.0
        return ordered - taken if ordered - taken > margin + 0.001 else 0.0

    def _fp_animals_to_come(self):
        """More animals can be taken in: none was yet, or a part of the ordered weight is still missing (they can
        arrive in several batches). Animals that are not bought by weight give no answer: then the vehicle decides."""
        animals = self._fp_goods().filtered('fp_is_animal')
        receipts = self.sudo().picking_ids.filtered(lambda p: p.picking_type_code == 'incoming')
        if receipts and all(p.state in ('done', 'cancel') for p in receipts):
            return False  # received, and nothing more is expected
        return animals != self._fp_by_weight(animals) or any(self._fp_remaining_weight(a) for a in animals) \
            or bool(self._fp_not_arrived(self._fp_open_backorders()) & animals)

    def _fp_not_arrived(self, pickings):
        """The products on these receipts of which nothing that was inspected is left to receive: the rest, or the
        replacement of what was rejected, still has to come. Only known for what is bought by weight."""
        products = pickings.move_ids.filtered(lambda m: m.state not in ('done', 'cancel')).product_id
        return self._fp_by_weight(products & self._fp_goods()).filtered(lambda p: self._fp_accepted_quantity(p) == 0)

    def _fp_waiting_blockers(self, pickings):
        """A backorder is not received (nor closed) by mistake while nothing of it has come."""
        for picking in pickings.filtered('backorder_id'):
            products = picking.move_ids.filtered(lambda m: m.state not in ('done', 'cancel')).product_id
            if products and products == self._fp_not_arrived(picking):
                return [_('The rest of %(products)s has not arrived yet (receipt %(receipt)s). Enter its vehicle and its '
                          'animal intake or carcass first, or cancel the receipt when nothing more comes.',
                          products=', '.join(products.mapped('display_name')), receipt=picking.name)]
        return []

    def _fp_meat_to_come(self):
        """The meat that needs another carcass: the rest of it is on a backorder and nothing of its inspected carcasses
        is left to receive. Meat that is not bought by weight: another vehicle brought some."""
        if self.fp_carcass_not_needed:
            return self.env['product.product']
        carcasses = self._fp_bought_carcasses()
        meats = carcasses.product_id.filtered('fp_is_meat') - self.sudo().fp_no_carcass_product_ids
        by_weight = self._fp_by_weight(meats)
        waiting = self._fp_open_backorders().move_ids.filtered(lambda m: m.state not in ('done', 'cancel')).product_id
        to_come = (by_weight & waiting).filtered(
            lambda p: all(c.state == 'inspected' for c in carcasses if c.product_id == p)
            and not self._fp_accepted_quantity(p))
        if self.sudo().company_id.fp_gate_entry_enabled and self._fp_entry_without_carcass():
            to_come |= meats - by_weight
        return to_come

    def action_fp_create_carcass(self):
        self.ensure_one()
        if not self.fp_can_create_carcass:
            raise UserError(_('A carcass cannot be created from %s: it needs a confirmed order with a meat product '
                              'without a carcass, Carcass intake on in the settings and, when gate entries are used, '
                              'a vehicle with a passed inspection.', self.name))
        entry = self._fp_entry_without_carcass() if self.fp_gate_entry_enabled else self.env['gate.entry']
        if len(self._fp_meat_to_ask()) > 1:
            return self._fp_carcass_question()
        meat = (self._fp_meat_to_ask() or self._fp_meat_to_come())[:1]
        self.env['fp.quality.test.template']._fp_require_intake_template('carcass', meat)
        return self._fp_intake_action(_('Carcass'), 'carcass.intake', self.env['carcass.intake'],
                                      default_product_id=meat.id, default_gate_entry_id=entry.id,
                                      default_hot_weight=self._fp_expected_weight(meat, entry),
                                      **({'default_species': meat.fp_species} if meat.fp_species else {}))

    @api.model
    def _get_view_cache_key(self, view_id=None, view_type='form', **options):
        return super()._get_view_cache_key(view_id, view_type, **options) + (self._fp_reads_order_only(),)

    @api.model
    def _fp_reads_order_only(self):
        """The gate and the inspectors open an order to start their own records from it."""
        return not self.env.su and not any(self.env.user.has_group(group) for group in (
            'purchase.group_purchase_user', 'stock.group_stock_user', 'account.group_account_invoice'))

    @api.model
    def _get_view(self, view_id=None, view_type='form', **options):
        """Leave out the purchasing buttons they may not use, and what they may not read."""
        arch, view = super()._get_view(view_id, view_type, **options)
        if view_type == 'form' and self._fp_reads_order_only():
            own = ('action_create_gate_entry', 'action_fp_create_livestock', 'action_fp_create_carcass')
            for button in arch.xpath('//header/button | //header/widget'):  # the widget uploads a bill
                if button.get('name') not in own:
                    button.getparent().remove(button)
            # they may not read the bills, nor the transfers that the on-time rate and the arrival are taken from
            for name in ('on_time_rate', 'is_shipped', 'invoice_ids'):
                for node in arch.xpath("//field[@name='%s'] | //*[contains(@invisible, '%s')]" % (name, name)):
                    if node.getparent() is not None:
                        node.getparent().remove(node)
        return arch, view

    @api.depends('gate_entry_ids')
    def _compute_gate_entry_count(self):
        for order in self:
            order.gate_entry_count = len(order.gate_entry_ids)

    def action_create_gate_entry(self):
        """Ask the number of vehicles, and the number and driver of each, then create the gate entries."""
        self.ensure_one()
        if not self.fp_gate_entry_enabled:
            raise UserError(_('Switch on Gate entry in the settings to create gate entries.'))
        issues = self._fp_open_quality_issues(self._fp_arrival_checks())
        if issues:
            raise UserError(_('Close the open %(issues)s of this order before creating a gate entry.',
                              issues=issues))
        if not self.fp_can_create_gate_entry:
            raise UserError(_('The vehicles of %s are already entered. A vehicle that comes extra is added in the menu '
                              'Gate Entries.', self.name))
        wizard = self.env['gate.entry.create.wizard'].create({'purchase_id': self.id, 'vehicle_count': 1})
        wizard.line_ids = [Command.create({})]
        return {
            'name': _('Create Gate Entry'), 'type': 'ir.actions.act_window', 'res_model': wizard._name,
            'res_id': wizard.id, 'view_mode': 'form', 'target': 'new',
        }

    def _fp_arrival_checks(self):
        """The quality checks of the vehicles (vehicle inspection) and of the receipts of the order."""
        order = self.sudo()
        return self.env['fp.quality.check'].sudo().search([
            '|', ('gate_entry_id', 'in', order.gate_entry_ids.ids), ('picking_id', 'in', order.picking_ids.ids)])

    def _fp_quality_blockers(self):
        """Nothing is received while an NCR or CAPA of the order is open, wherever it was raised: its vehicles,
        receipts, animals or carcasses. They are closed by hand."""
        self.ensure_one()
        order = self.sudo()
        intakes, carcasses = order.fp_livestock_intake_ids, order.fp_carcass_ids
        carcasses |= intakes.carcass_ids
        checks = self._fp_arrival_checks() | intakes.qc_check_ids | carcasses.qc_check_ids
        issues = self._fp_open_quality_issues(checks, intakes.fp_ncr_id | carcasses.fp_ncr_id)
        return [_('Order %(order)s has open quality issues: %(issues)s. Close them before the goods are received.',
                  order=self.name, issues=issues)] if issues else []

    def _fp_open_quality_issues(self, checks, ncrs=None):
        """The NCRs and CAPAs of these checks that are still open, as one readable text ('' when none)."""
        found = checks.ncr_id | checks.hold_ids.ncr_id | (ncrs or self.env['fp.ncr'].sudo())
        ncrs = found.filtered(lambda n: n.state != 'closed')
        capas = self.env['fp.capa'].sudo().search([
            '|', '|', ('check_id', 'in', checks.ids), ('ncr_id', 'in', found.ids),
            ('oos_id.check_id', 'in', checks.ids),
            ('state', 'not in', ('closed', 'cancel'))])
        capas = capas.filtered(lambda c: c.state not in ('closed', 'cancel'))
        parts = []
        if ncrs:
            parts.append(_('NCR %s', ', '.join(ncrs.mapped('name'))))
        if capas:
            parts.append(_('CAPA %s', ', '.join(capas.mapped('name'))))
        return ' and '.join(parts)

    def action_view_gate_entries(self):
        self.ensure_one()
        return {
            'name': _('Gate Entries'),
            'type': 'ir.actions.act_window',
            'res_model': 'gate.entry',
            'view_mode': 'list,form',
            'domain': [('purchase_id', '=', self.id)],
            'context': {'default_purchase_id': self.id, 'default_partner_id': self.partner_id.id},
        }

    def _fp_gate_blockers(self):
        """What is still missing at the gate: a gate entry, and every vehicle inspected, weighed and not on hold."""
        self.ensure_one()
        if self.sudo().company_id.fp_gate_entry_enabled:
            entries = self.sudo().gate_entry_ids.filtered(lambda e: e.state not in ('cancelled', 'refused'))
            if not entries:
                return [_('Gate entry not created. Create it and complete the vehicle inspection first.')]
            on_hold = entries.filtered('on_hold')
            if on_hold:
                return [_('Gate entry %s is on hold.', ', '.join(on_hold.mapped('name')))]
            waiting = entries.filtered(lambda e: not e._fp_is_inspected())
            if waiting:
                return [_('Vehicle inspection of %s is not done.', ', '.join(waiting.mapped('name')))]
            waiting = entries.filtered(lambda e: not any(t.state == 'done' for t in e.ticket_ids))
            if waiting:
                return [_('Weighbridge ticket of %s is not done. Weigh the vehicle and validate the ticket first.',
                          ', '.join(waiting.mapped('name')))]
        return []

    def _fp_livestock_blockers(self):
        """The live animals of the order are taken in and inspected before they are received."""
        self.ensure_one()
        order = self.sudo()
        intakes = order.fp_livestock_intake_ids.filtered(lambda i: i.state != 'cancel')
        waiting = intakes.filtered(lambda i: i.state in ('draft', 'lairage'))
        if waiting:
            return [_('Animal intake %s is not Inspected yet: complete its health checks first.',
                      ', '.join(waiting.mapped('name')))]
        for intake in intakes if order.company_id.fp_livestock_enabled else ():
            blocker = intake._fp_unfinished()
            if blocker:
                return [blocker]
        animals = order.order_line.product_id.filtered('fp_is_animal')
        if intakes or not animals or not order.company_id.fp_livestock_enabled:
            return []
        names = ', '.join(animals.mapped('display_name'))
        return [_('Animal intake not created for %s. Use Create Animal Intake and complete its health checks first.',
                  names)]

    def _fp_must_ask_carcass(self):
        """The order has meat without a carcass, and nobody said that it needs none."""
        self.ensure_one()
        return (self.sudo().company_id.fp_carcass_enabled and not self.fp_carcass_not_needed
                and bool(self._fp_meat_to_ask()))

    def _fp_receive_blockers(self):
        """The one thing that still stops the goods of this order from being received, as a list of 0 or 1 message.
        First the vehicle: a gate entry of the order with a passed vehicle inspection (or one let in without
        inspection on purpose), unless the company does not use gate entries. Then its live animals and carcasses,
        and only then the quality checks of the receipts."""
        self.ensure_one()
        blockers = self._fp_gate_blockers()
        if blockers:
            return blockers
        blockers = self._fp_livestock_blockers()
        if blockers:
            return blockers
        blockers = self._fp_carcass_blockers() or self._fp_waiting_blockers(self._fp_open_backorders())
        if blockers:
            return blockers
        checks = self.env['fp.quality.check'].sudo().search([
            ('picking_id', 'in', self.picking_ids.ids), ('state', 'not in', ('pass', 'cancel'))])
        if checks:
            return [_('Quality check %s of the receipt is not done.', ', '.join(checks.mapped('name')))]
        return self._fp_quality_blockers()

    def _fp_carcass_blockers(self):
        """The carcasses of the bought meat are inspected before the meat is received. Passed or failed, an inspected
        carcass is done: the rejected ones are only not received (_fp_rejected_meat)."""
        self.ensure_one()
        carcasses = self._fp_bought_carcasses() if self.sudo().company_id.fp_carcass_enabled else ()
        for carcass in carcasses:
            check = carcass.qc_check_id
            if check.state not in ('pass', 'fail'):
                return [_('Inspection check %(check)s of carcass %(carcass)s is not done.',
                          check=check.name or '', carcass=carcass.carcass_number)]
            if carcass.state != 'inspected':
                return [_('Carcass %s is not Inspected yet: open it and finish the inspection (weight, and disposal '
                          'of a rejected part).', carcass.carcass_number)]
        return []

    def _fp_rejected_meat(self):
        """The meat of which every carcass was rejected: none of it is received."""
        self.ensure_one()
        if not self.sudo().company_id.fp_carcass_enabled:
            return self.env['product.product']
        carcasses = self._fp_bought_carcasses()
        return carcasses.filtered(lambda c: c.state == 'inspected').product_id - carcasses.filtered(
            lambda c: c.inspection_result != 'rejected').product_id

    def _fp_receipt_blockers(self, picking):
        """The same rules when a receipt of the order is validated without the Receive button (the Receipt smart
        button, or the inventory). The quality checks of the receipt have their own rule."""
        self.ensure_one()
        blockers = self._fp_gate_blockers() or self._fp_livestock_blockers() or self._fp_carcass_blockers() \
            or self._fp_waiting_blockers(picking)
        if blockers:
            return blockers
        if self._fp_must_ask_carcass():
            return [_('%(meat)s has no carcass inspection. Click Receive on %(order)s to create its carcass, or to '
                      'say that none is needed.', order=self.name,
                      meat=', '.join(self._fp_meat_to_ask().mapped('display_name')))]
        received = picking.move_ids.filtered(
            lambda m: m.state != 'cancel' and m.quantity > 0).product_id & self._fp_rejected_meat()
        if received:
            return [_('%s was rejected at the carcass inspection: set its received quantity to 0.',
                      ', '.join(received.mapped('display_name')))]
        for product in self._fp_by_weight(self._fp_goods()):
            limit = self._fp_accepted_quantity(product)
            quantity = sum(m.product_uom._compute_quantity(m.quantity, product.uom_id) for m in picking.move_ids
                           if m.product_id == product and m.state != 'cancel')
            if limit is not None and product.uom_id.compare(quantity, limit) > 0:
                return [_('Only %(limit)s %(uom)s of %(product)s was accepted at the inspection, and the '
                          'receipt has %(quantity)s. Correct the quantity, or take in the rest first.',
                          limit=round(limit, 3), quantity=round(quantity, 3), uom=product.uom_id.name,
                          product=product.display_name)]
        blockers = self._fp_quality_blockers()
        if blockers:
            return blockers
        if self._fp_must_confirm_weight():
            return [_('The weight is more than was ordered on %(order)s (%(text)s). A purchasing user has to confirm it with '
                      'Check Weight on the order first.', order=self.name, text=self._fp_weight_text())]
        return []

    def action_fp_receive(self):
        """The Receive button of the order: only once the gate entry is weighed and the quality checks passed.
        (The Receipt smart button is not checked: it only opens the receipts.)"""
        for order in self:
            blockers = order._fp_receive_blockers()
            # asked after the vehicle and the live animals, before the quality checks of the receipt
            if len(self) == 1 and order._fp_must_ask_carcass() and not order._fp_gate_blockers() \
                    and not order._fp_livestock_blockers():
                return order._fp_carcass_question(before_receipt=True)
            if blockers:
                raise UserError('\n'.join(blockers))
            if order._fp_must_confirm_weight():
                if len(self) == 1:
                    return order.action_fp_check_weight()
                raise UserError(_('The weight is more than was ordered on %(order)s (%(text)s). Confirm it on the order first.',
                                  order=order.name, text=order._fp_weight_text()))
            order._fp_limit_quantities()
            order._fp_set_rejected_quantity()
        return self.action_view_picking()

    def _fp_limit_quantities(self):
        """Nothing is proposed on the receipt that was rejected or did not come (one of several animals)."""
        for product in self._fp_rejected_meat() | self._fp_goods().filtered('fp_is_animal'):
            limit = 0.0 if product in self._fp_rejected_meat() else self._fp_accepted_quantity(product)
            quantity = sum(m.product_uom._compute_quantity(m.quantity, product.uom_id) for m in self.sudo().picking_ids.move_ids
                           if m.product_id == product and m.state not in ('done', 'cancel') and m.picking_code == 'incoming')
            if limit is not None and product.uom_id.compare(quantity, limit) > 0:
                self._fp_set_accepted_quantity(product)

    def _fp_link_received_lots(self, picking):
        """Tell the lots the user entered on a validated receipt which bought carcass they are: the lot named like
        the carcass, or the only lot for the only carcass. They then show its inspection and cooking-only mark."""
        self.ensure_one()
        carcasses = self.sudo().fp_carcass_ids.filtered(lambda c: c.state != 'cancel' and c._fp_is_bought()).filtered(
            lambda c: c.state == 'inspected' and c.inspection_result != 'rejected' and not c.lot_id)
        lots = picking.move_line_ids.lot_id.filtered(
            lambda l: l.product_id in carcasses.product_id and not l.fp_carcass_id)
        for carcass in carcasses:
            lot = lots.filtered(lambda l, c=carcass: l.product_id == c.product_id and l.name == c.carcass_number)
            if not lot and len(carcasses) == len(lots) == 1 and lots.product_id == carcass.product_id:
                lot = lots
            if lot:
                lot.write({'fp_carcass_id': carcass.id, 'fp_use_restriction': _('Cook only')
                           if carcass.inspection_result == 'cook_only' else lot.fp_use_restriction})
                carcass.lot_id = lot
                carcass._fp_link_check_to_lot()

    # ------------------------------------------------------------------
    # Ordered weight, weighed weight, received weight
    # ------------------------------------------------------------------
    # A product bought by weight (kg, g, ton, ...) is ordered with an expected weight. What is received, and billed,
    # is the weight measured when it arrives. All weights here are in kg.
    fp_weight_question = fields.Char(string='Weight to Confirm', compute='_compute_fp_weight_question', compute_sudo=True)
    fp_weight_confirmed = fields.Char(
        string='Confirmed Weights', copy=False, readonly=True,
        help='The weights that were accepted although they differ from the order. Asked again when they change.')

    @api.model
    def _fp_by_weight(self, products):
        kg = self.env.ref('uom.product_uom_kgm')
        return products.filtered(lambda p: p.type == 'consu' and p.uom_id._has_common_reference(kg))

    @api.model
    def _fp_to_kg(self, quantity, uom):
        return uom._compute_quantity(quantity, self.env.ref('uom.product_uom_kgm'), round=False)

    def _fp_ordered_weight(self, products):
        """The ordered weight of these products together; those not bought by weight do not count."""
        products = self._fp_by_weight(products._origin)  # also asked from a form that is not saved yet
        lines = self._origin.sudo().order_line.filtered(lambda l: l.product_id in products)
        return sum(self._fp_to_kg(l.product_qty, l.product_uom_id) for l in lines)

    def _fp_vehicle_weight(self):
        """The net weight of the vehicles of the order on their weighbridge tickets."""
        order = self.sudo()
        if not order.company_id.fp_gate_entry_enabled:
            return 0.0
        return sum(order.gate_entry_ids.filtered(
            lambda e: e.state not in ('cancelled', 'refused')).mapped('latest_net_weight'))

    def _fp_goods(self):
        return self.sudo().order_line.product_id.filtered(lambda p: p.type == 'consu')

    def _fp_counted_intakes(self):
        order = self.sudo()
        return order.fp_livestock_intake_ids.filtered(lambda i: i.state != 'cancel') \
            if order.company_id.fp_livestock_enabled else order.fp_livestock_intake_ids.browse()

    def _fp_weighed(self, product):
        """The weight of a product when it arrived: of its carcasses, of its animals, or of the vehicles that brought
        nothing else. None when it was not weighed by itself."""
        self.ensure_one()
        carcasses = self._fp_bought_carcasses().filtered(lambda c: c.product_id == product)
        if carcasses:
            return sum(c.cold_weight or c.hot_weight for c in carcasses)
        lines = self._fp_counted_intakes().line_ids.filtered(lambda l: l.product_id == product)
        weights = lines._fp_weights()
        if weights:
            return sum(weights.values())
        return (self._fp_vehicle_weight() or None) if self._fp_goods() == product else None

    def _fp_weight_differences(self):
        """[(name, ordered, weighed)] of what arrived with more weight than was ordered, beyond the tolerance."""
        self.ensure_one()
        order = self.sudo()
        if order.state not in ('purchase', 'done') or not order.picking_ids.filtered(
                lambda p: p.picking_type_code == 'incoming' and p.state not in ('done', 'cancel')):
            return []
        goods, rows, total = self._fp_goods(), [], 0.0
        backorders = self._fp_open_backorders()
        for product in self._fp_by_weight(goods):
            ordered, weighed = self._fp_ordered_weight(product), self._fp_weighed(product)
            if backorders and weighed:  # what was rejected or lost earlier is replaced: only what is accepted counts
                weighed = self._fp_accepted_weight(product) or 0.0
            total += weighed or 0.0
            if weighed and ordered and self._fp_too_heavy(weighed, ordered):
                rows.append((product.display_name, ordered, weighed))
        # the vehicles, unless the products already add up to what they brought
        vehicle, ordered = self._fp_vehicle_weight(), self._fp_ordered_weight(self._fp_vehicle_goods())
        if backorders:  # the vehicles that bring the rest, and only the rest
            last = order.gate_entry_ids.filtered(
                lambda e: e.picking_id in backorders and e.state not in ('cancelled', 'refused'))[-1:]
            _products, ordered, others = self._fp_vehicle_limit(last) if last else (goods, 0.0, 0.0)
            vehicle, total = last.latest_net_weight + others, 0.0
        if vehicle and ordered and self._fp_too_heavy(vehicle, ordered) and self._fp_too_heavy(vehicle, total):
            name = _('Live animals on the weighbridge') if any(self._fp_vehicle_goods().mapped('fp_is_animal')) \
                else _('Whole load on the weighbridge')
            rows.append((_('%(name)s (entered per product: %(total)s kg)', name=name, total=round(total, 3))
                         if total else name, ordered, vehicle))
        return rows

    @api.model
    def _fp_too_heavy(self, weight, ordered):
        """More than was ordered, beyond the tolerance. Less is normal: the rest comes later, or never."""
        return weight > ordered * (1 + self.env['livestock.intake']._weight_tolerance() / 100.0) + 0.001

    def _fp_vehicle_goods(self):
        """The products the weighbridge weight is compared with: the live animals of the order when it has some (its
        meat is weighed as carcass), else everything. Nothing when a part of the order is not bought by weight."""
        goods = self._fp_goods()
        if goods != self._fp_by_weight(goods):
            return goods.browse()
        animals = goods.filtered('fp_is_animal') if self.sudo().company_id.fp_livestock_enabled else goods.browse()
        return animals or goods

    def _fp_vehicle_limit(self, entry):
        """(products, ordered weight, weight on the other vehicles) for the weighbridge ticket of one vehicle."""
        order, products = self.sudo(), self._fp_vehicle_goods()
        # a vehicle for a backorder brings the rest: it is compared with what is on that receipt
        backorder = entry.picking_id if entry.picking_id.backorder_id else entry.picking_id.browse()
        others = order.gate_entry_ids.filtered(
            lambda e: e.state not in ('cancelled', 'refused')
            and (e.picking_id == backorder if backorder else not e.picking_id.backorder_id)) - entry
        goods = self._fp_goods()
        if backorder:
            goods &= backorder.move_ids.product_id
            products = products & goods or goods if products else products
        rest = goods - products

        def ordered_weight(of):
            if backorder:
                return sum(self._fp_to_kg(m.product_uom_qty, m.product_uom) for m in backorder.move_ids
                           if m.product_id in of and m.state != 'cancel')
            return self._fp_ordered_weight(of)

        def meat_only(vehicle):
            return bool(vehicle.carcass_ids.filtered(lambda c: c.state != 'cancel' and not c.livestock_intake_id)
                        and not vehicle.livestock_intake_ids.filtered(lambda i: i.state != 'cancel'))

        if products and rest:  # live animals and meat: a vehicle that brings only the meat counts for the meat
            meat = others.filtered(meat_only)
            brought = sum((others - meat).mapped('latest_net_weight'))
            ordered = ordered_weight(products)
            if meat_only(entry) or (not entry.livestock_intake_ids and brought >= ordered > 0):
                return rest, ordered_weight(rest), sum(meat.mapped('latest_net_weight'))
            return products, ordered, brought
        return products, ordered_weight(products), sum(others.mapped('latest_net_weight'))

    def _fp_weight_key(self):
        return ' | '.join('%s: %.3f / %.3f' % row for row in self._fp_weight_differences())

    def _fp_must_confirm_weight(self):
        """The weights differ from the order, and nobody accepted these weights yet."""
        self.ensure_one()
        key = self._fp_weight_key()
        return bool(key) and key != self.sudo().fp_weight_confirmed

    def _fp_weight_text(self):
        return '; '.join(_('%(name)s: ordered %(ordered)s kg, weighed %(weighed)s kg', name=name,
                           ordered=round(ordered, 3), weighed=round(weighed, 3))
                         for name, ordered, weighed in self._fp_weight_differences())

    @api.depends('state', 'order_line.product_qty', 'order_line.product_id', 'gate_entry_ids.latest_net_weight',
                 'gate_entry_ids.state', 'fp_carcass_ids.state', 'fp_carcass_ids.hot_weight',
                 'fp_carcass_ids.cold_weight', 'fp_livestock_intake_ids.state', 'fp_livestock_intake_ids.total_live_weight',
                 'picking_ids.state', 'fp_weight_confirmed')
    def _compute_fp_weight_question(self):
        """Shown on the order once everything is weighed and inspected."""
        for order in self:
            ready = order.state in ('purchase', 'done') and order._fp_must_confirm_weight() and not (
                order._fp_gate_blockers() or order._fp_livestock_blockers() or order._fp_carcass_blockers()
                or order._fp_must_ask_carcass())
            order.fp_weight_question = order._fp_weight_text() if ready else False

    def action_fp_check_weight(self):
        """Ask the purchasing user whether the weight that arrived is right."""
        self.ensure_one()
        wizard = self.env['purchase.weight.wizard'].create({'purchase_id': self.id})
        return {
            'name': _('Weight Is More Than Ordered'), 'type': 'ir.actions.act_window', 'res_model': wizard._name,
            'res_id': wizard.id, 'view_mode': 'form', 'target': 'new',
        }

    def _fp_confirm_weight(self):
        """The weights are right: they are what is received."""
        self.ensure_one()
        order, text = self.sudo(), self._fp_weight_text()
        order.fp_weight_confirmed = self._fp_weight_key()
        order.message_post(body=_('Weight confirmed by %(user)s. %(text)s', user=self.env.user.name, text=text))
        for product in self._fp_by_weight(self._fp_goods()):
            order._fp_set_accepted_quantity(product, vehicle=True)

    def _fp_accepted_weight(self, product, vehicle=False):
        """The weight (kg) of a product accepted at the inspection of its carcasses. For live animals too: what is
        left after slaughter is received, not the live weight. None when it was not inspected or is not bought by
        weight. With ``vehicle``, the weight on the weighbridge counts for the only product of an order."""
        self.ensure_one()
        if not self._fp_by_weight(product):
            return None
        order = self.sudo()
        carcasses = self._fp_bought_carcasses().filtered(lambda c: c.product_id == product) \
            if order.company_id.fp_carcass_enabled else self.env['carcass.intake']
        if carcasses:
            return sum(carcasses.filtered(lambda c: c.state == 'inspected').mapped('accepted_weight'))
        intakes = self._fp_counted_intakes().filtered(lambda i: i.state in ('inspected', 'done'))
        lines = intakes.line_ids.filtered(lambda l: l.product_id == product)
        results = lines._fp_results()
        if results:
            return sum(accepted for accepted, _rejected in results.values())
        if product.fp_is_animal and intakes and not lines:
            return 0.0  # other animals of the order came, these did not
        if vehicle and self._fp_goods() == product and self._fp_vehicle_weight():
            return self._fp_vehicle_weight()
        return None

    def _fp_accepted_quantity(self, product, vehicle=False):
        """What may still be received of a product, in its unit: the accepted weight less what was received before."""
        accepted = self._fp_accepted_weight(product, vehicle=vehicle)
        if accepted is None:
            return None
        done = sum(self._fp_to_kg(m.quantity, m.product_uom) for m in self.sudo().picking_ids.move_ids
                   if m.product_id == product and m.state == 'done' and m.picking_code == 'incoming')
        kg = self.env.ref('uom.product_uom_kgm')
        return kg._compute_quantity(max(accepted - done, 0.0), product.uom_id, rounding_method='HALF-UP')

    def _fp_set_accepted_quantity(self, product, vehicle=False):
        """The inspection is finished, or the weight confirmed: that weight becomes the quantity to receive."""
        self._fp_set_rejected_quantity()
        for order in self.sudo():
            quantity = 0.0 if product in order._fp_rejected_meat() \
                else order._fp_accepted_quantity(product, vehicle=vehicle)
            moves = order.picking_ids.move_ids.filtered(
                lambda m: m.product_id == product and m.state not in ('done', 'cancel')
                and m.picking_code == 'incoming')
            if quantity is None or not moves:
                continue
            moves[:1].quantity = product.uom_id._compute_quantity(quantity, moves[:1].product_uom, rounding_method='HALF-UP')
            moves[1:].quantity = 0.0

    def _fp_rejected_at_inspection(self, product):
        """The weight (kg) and the reasons rejected at the inspection of the carcasses or animals of a product."""
        self.ensure_one()
        carcasses = self._fp_bought_carcasses().filtered(lambda c: c.product_id == product and c.state == 'inspected') \
            if self.sudo().company_id.fp_carcass_enabled else self.env['carcass.intake']
        if carcasses:
            rejected = carcasses.filtered(lambda c: c.rejected_weight > 0)
            return sum(rejected.mapped('rejected_weight')), rejected.rejection_reason_id.mapped('name')
        results = self._fp_counted_intakes().filtered(
            lambda i: i.state in ('inspected', 'done')).line_ids.filtered(lambda l: l.product_id == product)._fp_results()
        lines = self.env['livestock.intake.line'].browse(line.id for line, (_ok, bad) in results.items() if bad > 0)
        own = self.env['carcass.intake'].sudo().search([
            ('livestock_line_id', 'in', lines.ids), ('state', '=', 'inspected'), ('rejected_weight', '>', 0)])
        reasons = (lines.rejection_reason_id | own.rejection_reason_id).mapped('name')
        if any(line.health_check_result == 'dead' or line.dead_count for line in lines):
            reasons.append(_('Dead on Arrival'))
        return sum(bad for _ok, bad in results.values()), reasons

    def _fp_set_rejected_quantity(self):
        """Show on the open receipts what was rejected at the inspection, with the reason. A quantity the user
        rejected on the receipt itself is kept."""
        kg = self.env.ref('uom.product_uom_kgm')
        for order in self.sudo():
            # what was rejected on a finished receipt stays there, also on a line of which nothing was received
            incoming = order.picking_ids.move_ids.filtered(
                lambda m: m.picking_code == 'incoming' and (m.state != 'cancel' or m.picking_id.state == 'done'))
            for product in incoming.product_id:
                moves = incoming.filtered(lambda m: m.product_id == product)
                done = moves.filtered(lambda m: m.state in ('done', 'cancel'))
                move = (moves - done)[:1]
                if not move:
                    continue
                weight, reasons = order._fp_rejected_at_inspection(product)
                if order._fp_by_weight(product):
                    weight -= sum(order._fp_to_kg(m.fp_inspection_rejected_qty, m.product_uom) for m in done)
                    quantity = kg._compute_quantity(max(weight, 0.0), move.product_uom, rounding_method='HALF-UP')
                else:  # not bought by weight: only known when all of it was rejected
                    quantity = move.product_uom_qty if product in order._fp_rejected_meat() else 0.0
                if move.product_uom.compare(quantity, move.fp_inspection_rejected_qty) == 0:
                    continue
                vals = {
                    'rejected_qty': max(move.rejected_qty - move.fp_inspection_rejected_qty, 0.0) + quantity,
                    'fp_inspection_rejected_qty': quantity,
                }
                if quantity and not move.rejection_reason:
                    vals['rejection_reason'] = ', '.join(reasons) or _('Rejected at the inspection')
                move.write(vals)
