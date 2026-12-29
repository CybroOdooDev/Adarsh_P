from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError


class WeighbridgeTicket(models.Model):
    _name = 'weighbridge.ticket'
    _description = 'Weighbridge Ticket'
    _inherit = ['mail.thread', 'fp.audit.mixin']
    _order = 'id desc'
    _fp_audit_fields = ('gross_weight', 'tare_weight', 'override_reason')
    _fp_audit_state_field = 'state'

    name = fields.Char(
        string='Ticket Number',
        required=True,
        copy=False,
        readonly=True,
        default=lambda self: _('New'),
        help='Unique sequence number for the weighbridge ticket.',
    )
    gate_entry_id = fields.Many2one(
        comodel_name='gate.entry',
        string='Gate Entry',
        required=True,
        ondelete='restrict',
        tracking=True,
        help='Gate entry associated with this weighbridge ticket.',
    )
    vehicle_number = fields.Char(
        string='Vehicle Number',
        related='gate_entry_id.vehicle_number',
        store=True,
        readonly=True,
        help='Vehicle registration number from the gate entry.',
    )
    driver_name = fields.Char(
        string='Driver',
        related='gate_entry_id.driver_name',
        store=True,
        readonly=True,
        help='Driver name from the gate entry.',
    )
    partner_id = fields.Many2one(
        comodel_name='res.partner',
        string='Partner',
        related='gate_entry_id.partner_id',
        store=True,
        readonly=True,
        help='Vendor or customer from the gate entry.',
    )
    gross_weight = fields.Float(
        string='Gross Weight (kg)',
        digits=(12, 2),
        tracking=True,
        help='Loaded vehicle weight recorded on the weighbridge in kilograms.',
    )
    gross_weight_datetime = fields.Datetime(
        string='Gross Weight Date/Time',
        help='Timestamp when the gross weight was recorded.',
    )
    tare_weight = fields.Float(
        string='Tare Weight (kg)',
        digits=(12, 2),
        tracking=True,
        help='Empty vehicle weight recorded on the weighbridge in kilograms.',
    )
    tare_weight_datetime = fields.Datetime(
        string='Tare Weight Date/Time',
        help='Timestamp when the tare weight was recorded.',
    )
    net_weight = fields.Float(
        string='Net Weight (kg)',
        compute='_compute_net_weight',
        store=True,
        digits=(12, 2),
        help='Calculated net cargo weight (Gross Weight - Tare Weight) in kilograms.',
    )
    fp_ordered_weight = fields.Float(
        string='Ordered Weight (kg)', compute='_compute_fp_ordered_weight', compute_sudo=True, digits=(12, 2),
        help='Of all vehicles of the purchase order together. Only the live animals count when the order has some: '
             'its meat is weighed as carcass.')
    fp_ordered_animals = fields.Boolean(compute='_compute_fp_ordered_weight', compute_sudo=True)
    fp_weight_warning = fields.Char(
        compute='_compute_fp_ordered_weight', compute_sudo=True,
        help='The net weight is more than the ordered weight.')
    operator_id = fields.Many2one(
        comodel_name='res.users',
        string='Operator',
        default=lambda self: self.env.user,
        tracking=True,
        help='Weighbridge operator who recorded this ticket.',
    )
    state = fields.Selection(
        selection=[
            ('draft', 'Draft'),
            ('weighed', 'Weighed'),
            ('done', 'Done'),
            ('cancelled', 'Cancelled'),
        ],
        string='Status',
        default='draft',
        required=True,
        tracking=True,
        copy=False,
        help='Current workflow state of the weighbridge ticket.',
    )
    weight_source = fields.Selection(
        selection=[
            ('manual', 'Manual'),
            ('device', 'Device'),
        ],
        string='Weight Source',
        default='manual',
        required=True,
        help='Source of the weight reading (Manual entry or Weighbridge Device).',
    )
    override_reason = fields.Text(
        string='Override / Reweigh Reason',
        copy=False,
        help='Reason provided for reweighing or reopening a validated ticket.',
    )
    reweigh_count = fields.Integer(
        string='Reweigh Count',
        default=0,
        readonly=True,
        copy=False,
        help='Number of times this ticket has been sent for reweighing.',
    )
    remarks = fields.Text(
        string='Remarks',
        help='Additional notes or observations from the weighbridge operator.',
    )
    company_id = fields.Many2one(
        comodel_name='res.company',
        string='Company',
        required=True,
        default=lambda self: self.env.company,
        help='Company associated with this weighbridge ticket.',
    )

    @api.depends('gate_entry_id.purchase_id.order_line.product_qty', 'gate_entry_id.purchase_id.gate_entry_ids.latest_net_weight',
                 'gate_entry_id.purchase_id.gate_entry_ids.state', 'gate_entry_id.carcass_ids.state',
                 'gate_entry_id.livestock_intake_ids.state', 'gross_weight', 'tare_weight')
    def _compute_fp_ordered_weight(self):
        for rec in self:
            order, entry = rec.gate_entry_id.purchase_id, rec.gate_entry_id._origin
            products, ordered, others = order._fp_vehicle_limit(entry) if order else (order.order_line.product_id, 0.0, 0.0)
            animals = any(products.mapped('fp_is_animal'))
            rec.fp_ordered_weight, rec.fp_ordered_animals, rec.fp_weight_warning = ordered, animals, False
            net = rec.gross_weight - rec.tare_weight if rec.gross_weight and rec.tare_weight else 0.0
            if not ordered or net <= 0 or not order._fp_too_heavy(net + others, ordered):
                continue
            values = {'net': net, 'others': others, 'ordered': ordered, 'diff': net + others - ordered,
                      'goods': _('of live animals') if animals else _('of goods')}
            rec.fp_weight_warning = _(
                'The net weight is %(net).2f kg, and the other vehicles of the order brought %(others).2f kg, but only '
                '%(ordered).2f kg %(goods)s was ordered: %(diff).2f kg too much. Check the gross and the tare weight.',
                **values) if others else _(
                'The net weight is %(net).2f kg, but only %(ordered).2f kg %(goods)s was ordered: %(diff).2f kg too '
                'much. Check the gross and the tare weight.', **values)

    @api.depends('gross_weight', 'tare_weight')
    def _compute_net_weight(self):
        for rec in self:
            # Net weight exists only once the tare weight is recorded.
            rec.net_weight = (rec.gross_weight - rec.tare_weight) if rec.tare_weight else 0.0

    @api.constrains('gross_weight', 'tare_weight', 'state')
    def _check_positive_weights(self):
        for rec in self:
            if rec.gross_weight < 0 or rec.tare_weight < 0:
                raise ValidationError(_('Weights cannot be negative.'))
            if rec.state in ('weighed', 'done') and rec.gross_weight <= 0:
                raise ValidationError(_('Gross weight must be greater than 0.'))
            if rec.state in ('weighed', 'done') and rec.tare_weight <= 0:
                raise ValidationError(_('Tare weight must be greater than 0.'))

    @api.constrains('gross_weight', 'tare_weight', 'net_weight', 'state')
    def _check_gross_tare_net(self):
        for rec in self:
            if rec.state in ('weighed', 'done'):
                if rec.gross_weight < rec.tare_weight:
                    raise ValidationError(
                        _('Gross weight (%.2f kg) must be greater than or equal to Tare weight (%.2f kg).')
                        % (rec.gross_weight, rec.tare_weight)
                    )
            if rec.state == 'done' and rec.net_weight <= 0:
                raise ValidationError(_('Net weight must be greater than 0 on validation.'))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', _('New')) == _('New'):
                vals['name'] = self.env['ir.sequence'].next_by_code('weighbridge.ticket') or _('New')
        return super().create(vals_list)

    def write(self, vals):
        weight_fields = {'gross_weight', 'tare_weight', 'gross_weight_datetime', 'tare_weight_datetime'}
        if weight_fields.intersection(vals.keys()) and not self.env.context.get('allow_weight_edit'):
            for rec in self:
                if rec.state == 'done':
                    raise UserError(_('Weights cannot be modified after the ticket is validated (Done).'))
        return super().write(vals)

    def action_record_weight(self):
        """Record the gross and tare weights together and move the ticket to Weighed."""
        for rec in self:
            if rec.state != 'draft':
                raise UserError(_('Weights can only be recorded in Draft state.'))
            if rec.gross_weight <= 0:
                raise ValidationError(_('Gross weight must be greater than 0.'))
            if rec.tare_weight <= 0:
                raise ValidationError(_('Tare weight must be greater than 0.'))
            if rec.gross_weight < rec.tare_weight:
                raise ValidationError(_('Gross weight must be at least equal to Tare weight.'))
            now = fields.Datetime.now()
            rec.write({
                'state': 'weighed',
                'gross_weight_datetime': rec.gross_weight_datetime or now,
                'tare_weight_datetime': rec.tare_weight_datetime or now,
            })

    def action_validate(self):
        for rec in self:
            if rec.state != 'weighed':
                raise UserError(_('Only tickets in Weighed state can be validated.'))
            if rec.gross_weight <= 0 or rec.tare_weight <= 0:
                raise ValidationError(_('Both gross and tare weights must be greater than 0.'))
            if rec.gross_weight < rec.tare_weight:
                raise ValidationError(_('Gross weight must be at least equal to Tare weight.'))
            if rec.net_weight <= 0:
                raise ValidationError(_('Net weight must be greater than 0 on validation.'))
            rec.write({'state': 'done'})
            if rec.gate_entry_id:
                # sudo: the weighbridge operator may not change the gate entry or the receipt
                entry = rec.gate_entry_id.sudo()
                entry.latest_net_weight = rec.net_weight
                if entry.picking_id:
                    entry.picking_id.weighbridge_net_weight = rec.net_weight

    def action_cancel(self):
        for rec in self:
            if rec.state == 'done':
                raise UserError(_('Cannot cancel a validated (Done) ticket. Reopen it first.'))
            rec.write({'state': 'cancelled'})

    def _state_label(self, state):
        return dict(self._fields['state']._description_selection(self.env)).get(state, state)

    def action_reweigh(self, reason=None):
        for rec in self:
            if rec.state not in ('weighed', 'done'):
                raise UserError(_('Reweigh is only available from Weighed or Done state.'))
            if not reason:
                return {
                    'name': _('Reweigh Ticket'),
                    'type': 'ir.actions.act_window',
                    'res_model': 'gate.reason.wizard',
                    'view_mode': 'form',
                    'target': 'new',
                    'context': {
                        'default_action_type': 'reweigh',
                        'default_ticket_id': rec.id,
                    },
                }
            old_state = rec.state
            old_tare = rec.tare_weight
            old_net = rec.net_weight
            count = rec.reweigh_count + 1
            # The audit trail (fp_base) takes the reason from the context; the standard field
            # tracking is switched off so the chatter shows one clear note instead of a
            # message per field.
            rec.with_context(
                allow_weight_edit=True,
                fp_reason=reason,
                tracking_disable=True,
            ).write({
                'state': 'draft',
                'tare_weight': 0.0,
                'tare_weight_datetime': False,
                'reweigh_count': count,
                'override_reason': reason,
            })
            picking = rec.gate_entry_id.picking_id
            if old_state == 'done' and picking:
                picking.sudo().weighbridge_net_weight = 0.0
            self.env['arrival.hooks'].post_event(
                rec,
                _('Reweigh #%s requested') % count,
                lines=[
                    _('Status: %(old)s \u2192 %(new)s') % {
                        'old': rec._state_label(old_state),
                        'new': rec._state_label('draft'),
                    },
                    _('Tare weight: %(old).2f kg \u2192 cleared (record the new tare weight)') % {'old': old_tare},
                    _('Net weight: %(old).2f kg \u2192 pending') % {'old': old_net},
                ],
                reason=reason,
            )
        return True

    def action_reopen(self, reason=None, password=None):
        if not self.env.user.has_group('fp_procurement.group_gate_manager'):
            raise AccessError(_('Only a Gate Manager can reopen a validated ticket.'))
        for rec in self:
            if rec.state != 'done':
                raise UserError(_('Only Done tickets can be reopened.'))
            if not reason:
                return {
                    'name': _('Reopen Weighbridge Ticket'),
                    'type': 'ir.actions.act_window',
                    'res_model': 'gate.reason.wizard',
                    'view_mode': 'form',
                    'target': 'new',
                    'context': {
                        'default_action_type': 'reopen',
                        'default_ticket_id': rec.id,
                    },
                }
            hooks = self.env['arrival.hooks']
            if password:
                hooks.require_signature(rec, _('Reopen ticket: %s') % reason, password=password)
            rec.with_context(fp_reason=reason, tracking_disable=True).write({
                'state': 'weighed',
                'override_reason': reason,
            })
            picking = rec.gate_entry_id.picking_id
            if picking:
                picking.sudo().weighbridge_net_weight = 0.0
            hooks.post_event(
                rec,
                _('Ticket reopened'),
                lines=[_('Status: %(old)s \u2192 %(new)s') % {
                    'old': rec._state_label('done'),
                    'new': rec._state_label('weighed'),
                }],
                reason=reason,
            )
        return True
