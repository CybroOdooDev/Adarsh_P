# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import UserError

LOT_ACTIONS = {
    'reserve': 'reserved',
    'consume': 'consumed',
    'deliver': 'delivered',
    'invoice': 'invoiced',
}


class StockLot(models.Model):
    _name = 'stock.lot'
    _inherit = ['stock.lot', 'fp.audit.mixin']
    _fp_audit_fields = ('fp_qa_state',)
    _fp_audit_state_field = 'fp_qa_state'

    fp_qa_state = fields.Selection(
        [('quarantine', 'Quarantine'), ('released', 'Released'), ('trial', 'R&D Trial'), ('rejected', 'Rejected')],
        string='QA decision', compute='_compute_fp_qa_state', store=True, readonly=False, precompute=True,
        copy=False, index=True,
        help="Quality assurance decision for this lot. R&D Trial lots are non-saleable.",
    )
    fp_hold_ids = fields.One2many('fp.hold', 'lot_id', string='Holds')
    fp_open_hold_count = fields.Integer(compute='_compute_fp_status', store=True)
    fp_status = fields.Selection(
        [('quarantine', 'Quarantine'), ('released', 'Released'), ('on_hold', 'On Hold'), ('trial', 'R&D Trial'), ('rejected', 'Rejected')],
        string='Lot status', compute='_compute_fp_status', store=True, index=True,
        help="Computed from the QA decision and the open holds. A lot with an open hold is On Hold. R&D Trial lots are non-saleable.",
    )
    fp_expiry_alerted = fields.Boolean(copy=False)

    @api.depends('product_id')
    def _compute_fp_qa_state(self):
        for lot in self:
            product = lot.product_id
            if product.fp_is_food and product.fp_default_lot_status == 'quarantine':
                lot.fp_qa_state = 'quarantine'
            else:
                lot.fp_qa_state = 'released'

    @api.depends('fp_qa_state', 'fp_hold_ids.state')
    def _compute_fp_status(self):
        for lot in self:
            open_holds = lot.fp_hold_ids.filtered(lambda hold: hold.state == 'open')
            lot.fp_open_hold_count = len(open_holds)
            if lot.fp_qa_state == 'rejected':
                lot.fp_status = 'rejected'
            elif open_holds:
                lot.fp_status = 'on_hold'
            else:
                lot.fp_status = lot.fp_qa_state or 'released'

    def _fp_check_qa_rights(self):
        if not self.env.su and not self.env.user.has_group('fp_base.group_fp_manager'):
            raise UserError(self.env._("Only a Food Processing Manager can change the QA decision of a lot."))

    def write(self, vals):
        if 'fp_qa_state' in vals and not self.env.su:
            self._fp_check_qa_rights()
            if not self.env.context.get('fp_reason'):
                raise UserError(self.env._("A reason is required to change the QA decision of a lot."))
        return super().write(vals)

    def action_fp_open_holds(self):
        """Open the lot's open hold (or the list when there are several): holds
        are released from the hold record, not from the lot."""
        self.ensure_one()
        holds = self.fp_hold_ids.filtered(lambda hold: hold.state == 'open')
        action = {'type': 'ir.actions.act_window', 'res_model': 'fp.hold', 'name': self.env._("Open Holds")}
        if len(holds) == 1:
            return {**action, 'view_mode': 'form', 'views': [[False, 'form']], 'res_id': holds.id}
        return {**action, 'view_mode': 'list,form', 'views': [[False, 'list'], [False, 'form']],
                'domain': [('id', 'in', holds.ids)]}

    def action_fp_release(self, reason=None):
        """Release the lot (Food Processing Manager, with a reason). Open holds still block it."""
        reason = reason or self.env.context.get('fp_reason')
        if not reason:
            raise UserError(self.env._("A reason is required to release a lot."))
        for lot in self:
            if lot.fp_qa_state == 'rejected':
                raise UserError(self.env._("Lot %s is rejected and cannot be released.", lot.name))
            if lot.fp_qa_state == 'trial':
                raise UserError(self.env._("Lot %s is an R&D Trial lot and cannot be released for sale.", lot.name))
        self._fp_check_qa_rights()
        self.check_access('read')
        # the decision needs no inventory rights
        self.sudo().with_context(fp_reason=reason).write({'fp_qa_state': 'released'})
        return True

    def action_fp_reject(self, reason=None):
        reason = reason or self.env.context.get('fp_reason')
        if not reason:
            raise UserError(self.env._("A reason is required to reject a lot."))
        self._fp_check_qa_rights()
        self.check_access('read')
        self.sudo().with_context(fp_reason=reason).write({'fp_qa_state': 'rejected'})
        return True

    def _fp_blocking_lots(self):
        """Food lots that are not Released."""
        return self.filtered(lambda lot: lot.product_id.fp_is_food and lot.fp_status != 'released')

    @api.model
    def fp_assert_usable(self, lots, action, record=None):
        """Contract entry point: raise when a lot cannot be reserved, consumed,
        delivered or invoiced. Other modules call this before invoicing.

        A Food Processing Manager continues by passing ``fp_override_reason`` in the context;
        the override is logged.
        """
        if action not in LOT_ACTIONS:
            raise UserError(self.env._("Unknown lot action %s.", action))
        blocked = lots._fp_blocking_lots()
        if not blocked:
            return True
        messages = [
            self.env._("Lot %(lot)s is %(status)s and cannot be %(action)s.",
                       lot=lot.name, status=dict(lot._fields['fp_status']._description_selection(self.env))[lot.fp_status],
                       action=LOT_ACTIONS[action])
            for lot in blocked
        ]
        reason = self.env.context.get('fp_override_reason')
        if reason:
            self.env['fp.override'].check_override_allowed()
            for lot in blocked:
                self.env['fp.override'].log(action, lot, messages, reason)
            return True
        raise UserError('\n'.join(messages))

    @api.model
    def _cron_reject_expired(self):
        """Reject lots past expiry and move their stock to the blocked location."""
        now = fields.Datetime.now()
        lots = self.search([
            ('use_expiration_date', '=', True), ('expiration_date', '<=', now), ('fp_qa_state', '!=', 'rejected'),
        ]).filtered(lambda lot: lot.product_id.fp_is_food)
        for lot in lots:
            lot.with_context(fp_reason=self.env._("Expired on %s.", lot.expiration_date)).fp_qa_state = 'rejected'
            lot._fp_move_to_blocked_location()
            self.env['fp.alert'].notify('lot_expired', lot)
        return len(lots)

    def _fp_move_to_blocked_location(self):
        self.ensure_one()
        Move = self.env['stock.move'].sudo()
        quants = self.env['stock.quant'].sudo().search([
            ('lot_id', '=', self.id), ('location_id.usage', '=', 'internal'),
            ('location_id.fp_is_blocked', '=', False), ('quantity', '>', 0),
        ])
        for quant in quants:
            blocked = (quant.company_id or self.company_id or self.env.company)._fp_get_blocked_location()
            move = Move.create({
                'product_id': quant.product_id.id,
                'product_uom_qty': quant.quantity,
                'product_uom': quant.product_id.uom_id.id,
                'location_id': quant.location_id.id,
                'location_dest_id': blocked.id,
                'company_id': quant.company_id.id or self.env.company.id,
                'move_line_ids': [(0, 0, {
                    'product_id': quant.product_id.id,
                    'lot_id': self.id,
                    'quantity': quant.quantity,
                    'product_uom_id': quant.product_id.uom_id.id,
                    'location_id': quant.location_id.id,
                    'location_dest_id': blocked.id,
                })],
            })
            move.picked = True
            move._action_done()

    @api.model
    def _cron_near_expiry_alert(self):
        lots = self.search([
            ('use_expiration_date', '=', True), ('alert_date', '<=', fields.Datetime.now()),
            ('fp_expiry_alerted', '=', False), ('fp_status', '!=', 'rejected'),
        ]).filtered(lambda lot: lot.product_id.fp_is_food)
        for lot in lots:
            self.env['fp.alert'].notify('near_expiry', lot)
        lots.fp_expiry_alerted = True
        return len(lots)

    fp_check_ids = fields.One2many('fp.quality.check', 'lot_id', string='QC Checks')
    fp_check_count = fields.Integer(compute='_compute_fp_quality_counts')
    fp_coa_count = fields.Integer(compute='_compute_fp_quality_counts')

    def _compute_fp_quality_counts(self):
        """Count the QC checks and certificates of each lot."""
        def counts(model):
            """Number of records of a quality model per lot."""
            data = self.env[model].sudo()._read_group(
                [('lot_id', 'in', self.ids)], ['lot_id'], ['__count'])
            return {lot.id: n for lot, n in data}
        checks = counts('fp.quality.check')
        coas = counts('fp.quality.coa')
        for lot in self:
            lot.fp_check_count = checks.get(lot.id, 0)
            lot.fp_coa_count = coas.get(lot.id, 0)

    def _fp_release_checks(self):
        """The QC checks that decide whether the lot is released."""
        self.ensure_one()
        # a failed check whose OOS investigations were all invalidated is superseded by the retest
        return self.sudo().fp_check_ids.filtered(
            lambda c: c.state != 'cancel' and not (
                c.state == 'fail' and c.oos_ids and all(o.conclusion == 'invalid' for o in c.oos_ids)))

    def _fp_evaluate_release(self):
        """After a QC check is validated: release a quarantined lot whose checks all passed.

        A failed check puts the lot on hold (see ``fp.quality.check._on_fail``); open holds
        keep blocking the lot even if its QA decision is Released.
        """
        for lot in self:
            checks = lot._fp_release_checks()
            if (lot.fp_qa_state == 'quarantine' and checks
                    and all(c.state == 'pass' for c in checks)
                    and all(c.template_id.release_on_pass for c in checks if c.template_id)):
                lot.sudo().action_fp_release(self.env._("All QC checks passed."))

    def action_view_fp_checks(self):
        """Open the QC checks of the lot."""
        return self._fp_quality_action('fp_base.action_fp_quality_check')

    def action_view_fp_coas(self):
        """Open the certificates of analysis of the lot."""
        return self._fp_quality_action('fp_base.action_fp_quality_coa')

    def _fp_quality_action(self, xmlid):
        """Build a list action of a quality model filtered on this lot."""
        self.ensure_one()
        action = self.env['ir.actions.actions']._for_xml_id(xmlid)
        action['domain'] = [('lot_id', '=', self.id)]
        action['context'] = {'default_lot_id': self.id, 'default_product_id': self.product_id.id}
        return action
