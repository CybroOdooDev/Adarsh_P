from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError


class WeighbridgeTicket(models.Model):
    _name = 'weighbridge.ticket'
    _description = 'Weighbridge Ticket'
    _inherit = ['mail.thread']
    _order = 'id desc'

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
            ('gross_weight', 'Gross Weight'),
            ('tare_weight', 'Tare Weight'),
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

    @api.depends('gross_weight', 'tare_weight')
    def _compute_net_weight(self):
        for rec in self:
            rec.net_weight = (rec.gross_weight or 0.0) - (rec.tare_weight or 0.0)

    @api.constrains('gross_weight', 'tare_weight', 'state')
    def _check_positive_weights(self):
        for rec in self:
            if rec.gross_weight < 0 or rec.tare_weight < 0:
                raise ValidationError(_('Weights cannot be negative.'))
            if rec.state in ('gross_weight', 'tare_weight', 'done') and rec.gross_weight <= 0:
                raise ValidationError(_('Gross weight must be greater than 0.'))
            if rec.state in ('tare_weight', 'done') and rec.tare_weight <= 0:
                raise ValidationError(_('Tare weight must be greater than 0.'))

    @api.constrains('gross_weight', 'tare_weight', 'net_weight', 'state')
    def _check_gross_tare_net(self):
        for rec in self:
            if rec.state in ('tare_weight', 'done'):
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

    def action_record_gross_weight(self):
        for rec in self:
            if rec.state != 'draft':
                raise UserError(_('Gross weight can only be recorded in Draft state.'))
            if rec.gross_weight <= 0:
                raise ValidationError(_('Gross weight must be greater than 0.'))
            vals = {'state': 'gross_weight'}
            if not rec.gross_weight_datetime:
                vals['gross_weight_datetime'] = fields.Datetime.now()
            rec.write(vals)

    def action_record_tare_weight(self):
        for rec in self:
            if rec.state != 'gross_weight':
                raise UserError(_('Tare weight can only be recorded after Gross Weight.'))
            if rec.tare_weight <= 0:
                raise ValidationError(_('Tare weight must be greater than 0.'))
            vals = {'state': 'tare_weight'}
            if not rec.tare_weight_datetime:
                vals['tare_weight_datetime'] = fields.Datetime.now()
            rec.write(vals)

    def action_validate(self):
        for rec in self:
            if rec.state != 'tare_weight':
                raise UserError(_('Only tickets in Tare Weight state can be validated.'))
            if rec.gross_weight <= 0 or rec.tare_weight <= 0:
                raise ValidationError(_('Both gross and tare weights must be greater than 0.'))
            if rec.gross_weight < rec.tare_weight:
                raise ValidationError(_('Gross weight must be at least equal to Tare weight.'))
            if rec.net_weight <= 0:
                raise ValidationError(_('Net weight must be greater than 0 on validation.'))
            rec.write({'state': 'done'})
            if rec.gate_entry_id:
                rec.gate_entry_id.latest_net_weight = rec.net_weight
                if rec.gate_entry_id.picking_id:
                    rec.gate_entry_id.picking_id.weighbridge_net_weight = rec.net_weight

    def action_cancel(self):
        for rec in self:
            if rec.state == 'done':
                raise UserError(_('Cannot cancel a validated (Done) ticket. Reopen it first.'))
            rec.write({'state': 'cancelled'})

    def action_reweigh(self, reason=None):
        for rec in self:
            if rec.state not in ('tare_weight', 'done'):
                raise UserError(_('Reweigh is only available from Tare Weight or Done state.'))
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
            self.env['arrival.hooks'].log_change(
                rec,
                field='reweigh',
                old=f'gross={rec.gross_weight:.2f}, tare={rec.tare_weight:.2f}, net={rec.net_weight:.2f}',
                new='state=gross_weight, tare=0.0',
                reason=reason,
            )
            rec.with_context(allow_weight_edit=True).write({
                'state': 'gross_weight',
                'tare_weight': 0.0,
                'tare_weight_datetime': False,
                'reweigh_count': rec.reweigh_count + 1,
                'override_reason': reason,
            })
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
            hooks.log_change(rec, 'state', 'done', 'tare_weight', reason)
            if password:
                hooks.require_signature(rec, _('Reopen ticket: %s') % reason, password=password)
            rec.write({
                'state': 'tare_weight',
                'override_reason': reason,
            })
        return True
