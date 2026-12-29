import re
from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError


class GateEntry(models.Model):
    _name = 'gate.entry'
    _description = 'Gate Entry'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'entry_datetime desc, id desc'

    name = fields.Char(
        string='Reference',
        required=True,
        copy=False,
        readonly=True,
        default=lambda self: _('New'),
        help='Unique sequence number for the gate entry.',
    )
    state = fields.Selection(
        selection=[
            ('expected', 'Expected'),
            ('entered', 'Entered'),
            ('weighing', 'Weighing'),
            ('exited', 'Exited'),
            ('cancelled', 'Cancelled'),
            ('refused', 'Refused'),
        ],
        string='Status',
        default='expected',
        required=True,
        tracking=True,
        copy=False,
        help='Current gate status of the vehicle.',
    )
    vehicle_number = fields.Char(
        string='Vehicle Number',
        required=True,
        tracking=True,
        help='Vehicle registration number (automatically normalized to uppercase without spaces).',
    )
    vehicle_type = fields.Selection(
        selection=[
            ('truck', 'Truck'),
            ('trailer', 'Trailer'),
            ('tanker', 'Tanker'),
            ('pickup', 'Pickup'),
            ('car', 'Car'),
            ('other', 'Other'),
        ],
        string='Vehicle Type',
        default='truck',
        help='Type of vehicle arriving at the gate.',
    )
    driver_name = fields.Char(
        string='Driver Name',
        required=True,
        help='Full name of the vehicle driver.',
    )
    driver_mobile = fields.Char(
        string='Driver Mobile',
        help='Contact phone number of the driver.',
    )
    driver_license_no = fields.Char(
        string='Driver License No.',
        help='Driving license number of the driver.',
    )
    transporter = fields.Char(
        string='Transporter',
        help='Name of the transport company or carrier.',
    )
    partner_id = fields.Many2one(
        comodel_name='res.partner',
        string='Vendor',
        required=True,
        tracking=True,
        domain="[('vendor_approved', '=', True)]",
        help='Approved vendor associated with this gate entry (vendors with a valid vendor approval).',
    )
    purchase_id = fields.Many2one(
        comodel_name='purchase.order',
        string='Purchase Order',
        domain="[('partner_id', '=', partner_id), ('state', 'in', ('purchase', 'done'))]",
        tracking=True,
        help='Confirmed Purchase Order linked to this gate entry.',
    )
    picking_id = fields.Many2one(
        comodel_name='stock.picking',
        string='Stock Picking',
        domain="[('partner_id', '=', partner_id), ('state', 'not in', ('done', 'cancel'))]",
        tracking=True,
        help='Stock receipt or delivery order linked to this gate entry.',
    )
    on_hold = fields.Boolean(
        string='On Hold',
        default=False,
        tracking=True,
        help='Indicates whether this gate entry is currently on hold due to a failed inspection or NCR.',
    )
    ncr_ids = fields.One2many(
        comodel_name='arrival.ncr',
        inverse_name='gate_entry_id',
        string='NCRs',
        help='Non-conformance notes raised for this gate entry.',
    )
    inspection_ids = fields.One2many(
        comodel_name='fp.quality.check',
        inverse_name='gate_entry_id',
        string='Inspections',
        help='Vehicle & container inspections (QC checks) made for this gate entry.',
    )
    challan_no = fields.Char(
        string='Challan No.',
        help='Delivery challan or packing slip number.',
    )
    challan_date = fields.Date(
        string='Challan Date',
        help='Date on the delivery challan.',
    )
    lr_no = fields.Char(
        string='LR No.',
        help='Lorry Receipt / consignment note number.',
    )
    eway_bill_no = fields.Char(
        string='E-Way Bill No.',
        help='Electronic waybill number for goods movement.',
    )
    material_description = fields.Text(
        string='Material Description',
        help='Description of goods carried by the vehicle.',
    )
    package_count = fields.Integer(
        string='Package Count',
        help='Number of packages, bags, or pallets declared.',
    )
    declared_qty = fields.Float(
        string='Declared Quantity',
        help='Quantity declared on the accompanying documents.',
    )
    declared_uom = fields.Char(
        string='Declared UoM',
        default='kg',
        help='Unit of measure for the declared quantity (e.g., kg, tons, pcs).',
    )
    entry_datetime = fields.Datetime(
        string='Entry Date/Time',
        tracking=True,
        help='Date and time when the vehicle entered the premises.',
    )
    exit_datetime = fields.Datetime(
        string='Exit Date/Time',
        tracking=True,
        help='Date and time when the vehicle exited the premises.',
    )
    remarks = fields.Text(
        string='Purpose / Remarks',
        help='General purpose of visit or additional remarks.',
    )
    refusal_reason = fields.Text(
        string='Refusal / Override Reason',
        readonly=True,
        copy=False,
        help='Reason provided when refusing entry or overriding exit.',
    )
    company_id = fields.Many2one(
        comodel_name='res.company',
        string='Company',
        required=True,
        default=lambda self: self.env.company,
        help='Company associated with this gate entry.',
    )
    ticket_ids = fields.One2many(
        comodel_name='weighbridge.ticket',
        inverse_name='gate_entry_id',
        string='Weighbridge Tickets',
        help='Weighbridge tickets recorded for this gate entry.',
    )
    ticket_count = fields.Integer(
        string='Ticket Count',
        compute='_compute_ticket_count',
        help='Number of weighbridge tickets linked to this gate entry.',
    )
    latest_net_weight = fields.Float(
        string='Latest Net Weight (kg)',
        compute='_compute_latest_net_weight',
        store=True,
        help='Net weight in kg from the most recent validated weighbridge ticket.',
    )

    @staticmethod
    def _normalize_vehicle_number(vehicle_number):
        if not vehicle_number:
            return vehicle_number
        return re.sub(r'\s+', '', vehicle_number).upper()

    @api.onchange('vehicle_number')
    def _onchange_vehicle_number(self):
        if self.vehicle_number:
            self.vehicle_number = self._normalize_vehicle_number(self.vehicle_number)

    @api.onchange('purchase_id')
    def _onchange_purchase_id(self):
        if self.purchase_id:
            if self.purchase_id.partner_id:
                self.partner_id = self.purchase_id.partner_id
            lines = self.purchase_id.order_line.filtered(lambda l: not l.display_type)
            if lines:
                self.material_description = ', '.join(
                    f"{line.product_id.display_name} ({line.product_qty} {(line.product_uom_id if 'product_uom_id' in line._fields else line.product_uom).name})"
                    for line in lines
                )
                self.declared_qty = sum(lines.mapped('product_qty'))
                first_uom = lines[0].product_uom_id if 'product_uom_id' in lines[0]._fields else lines[0].product_uom
                if first_uom:
                    self.declared_uom = first_uom.name

    @api.constrains('partner_id', 'purchase_id')
    def _check_partner_purchase_match(self):
        for rec in self:
            if rec.purchase_id and rec.partner_id and rec.purchase_id.partner_id != rec.partner_id:
                raise ValidationError(
                    _('The selected Purchase Order partner (%s) must match the Gate Entry partner (%s).')
                    % (rec.purchase_id.partner_id.name, rec.partner_id.name)
                )

    @api.depends('ticket_ids')
    def _compute_ticket_count(self):
        for rec in self:
            rec.ticket_count = len(rec.ticket_ids)

    @api.depends('ticket_ids.state', 'ticket_ids.net_weight')
    def _compute_latest_net_weight(self):
        for rec in self:
            done_tickets = rec.ticket_ids.filtered(lambda t: t.state == 'done')
            if done_tickets:
                latest = done_tickets.sorted(key=lambda t: t.id, reverse=True)[0]
                rec.latest_net_weight = latest.net_weight
            else:
                rec.latest_net_weight = 0.0

    @api.constrains('vehicle_number', 'state')
    def _check_one_open_entry_per_vehicle(self):
        closed_states = ('exited', 'cancelled', 'refused')
        for rec in self:
            if rec.vehicle_number and rec.state not in closed_states:
                domain = [
                    ('id', '!=', rec.id),
                    ('vehicle_number', '=', rec.vehicle_number),
                    ('state', 'not in', closed_states),
                ]
                if self.search_count(domain) > 0:
                    raise ValidationError(
                        _('Vehicle %s already has an open gate entry.') % rec.vehicle_number
                    )

    @api.constrains('entry_datetime', 'exit_datetime')
    def _check_exit_after_entry(self):
        for rec in self:
            if rec.entry_datetime and rec.exit_datetime and rec.exit_datetime <= rec.entry_datetime:
                raise ValidationError(
                    _('Exit Date/Time must be later than Entry Date/Time.')
                )

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('vehicle_number'):
                vals['vehicle_number'] = self._normalize_vehicle_number(vals['vehicle_number'])
            if vals.get('name', _('New')) == _('New'):
                vals['name'] = self.env['ir.sequence'].next_by_code('gate.entry') or _('New')
        return super().create(vals_list)

    def write(self, vals):
        if vals.get('vehicle_number'):
            vals['vehicle_number'] = self._normalize_vehicle_number(vals['vehicle_number'])
        return super().write(vals)

    def action_mark_entered(self):
        for rec in self:
            if rec.state != 'expected':
                raise UserError(_('Only expected entries can be marked as entered.'))
            hooks = self.env['arrival.hooks']
            if not hooks.check_supplier_approved(rec.partner_id):
                problems = hooks.check_supplier_certificates(rec.partner_id)
                message = _('Supplier %s is not approved or their certificate has expired.') % rec.partner_id.name
                if problems:
                    message += '\n' + '\n'.join(problems)
                raise UserError(message)
            rec.write({
                'state': 'entered',
                'entry_datetime': fields.Datetime.now(),
            })

    def action_send_to_weighing(self):
        self.ensure_one()
        if self.state not in ('expected', 'entered', 'weighing'):
            raise UserError(_('Only expected, entered, or weighing vehicles can be sent to weighing.'))
        vals = {'state': 'weighing'}
        if not self.entry_datetime:
            vals['entry_datetime'] = fields.Datetime.now()
        self.write(vals)
        return self.action_create_weighbridge_ticket()

    def action_mark_exited(self, override_reason=None, password=None):
        for rec in self:
            if rec.state in ('exited', 'cancelled', 'refused'):
                raise UserError(_('Cannot mark an already closed gate entry as exited.'))
            has_done_ticket = any(t.state == 'done' for t in rec.ticket_ids)
            if not has_done_ticket:
                if override_reason:
                    if not self.env.user.has_group('fp_procurement.group_gate_manager'):
                        raise AccessError(_('Only a Gate Manager can override exit without a done weighbridge ticket.'))
                    hooks = self.env['arrival.hooks']
                    hooks.log_change(rec, 'exit_override', rec.state, 'exited', override_reason)
                    if password:
                        hooks.require_signature(rec, _('Exit override: %s') % override_reason, password=password)
                    rec.refusal_reason = override_reason
                else:
                    if self.env.user.has_group('fp_procurement.group_gate_manager'):
                        return {
                            'name': _('Override Exit Without Weighment'),
                            'type': 'ir.actions.act_window',
                            'res_model': 'gate.reason.wizard',
                            'view_mode': 'form',
                            'target': 'new',
                            'context': {
                                'default_action_type': 'override_exit',
                                'default_gate_entry_id': rec.id,
                            },
                        }
                    raise UserError(
                        _('Gate entries require at least one validated (Done) weighbridge ticket before exit.')
                    )
            vals = {'state': 'exited'}
            if not rec.exit_datetime:
                vals['exit_datetime'] = fields.Datetime.now()
            rec.write(vals)
        return True

    def action_cancel(self):
        for rec in self:
            if rec.state == 'exited':
                raise UserError(_('Cannot cancel an entry that has already exited.'))
            rec.write({'state': 'cancelled'})

    def action_refuse_entry(self, reason=None):
        for rec in self:
            if rec.state in ('exited', 'cancelled', 'refused'):
                raise UserError(_('Cannot refuse a closed gate entry.'))
            if not reason:
                return {
                    'name': _('Refuse Gate Entry'),
                    'type': 'ir.actions.act_window',
                    'res_model': 'gate.reason.wizard',
                    'view_mode': 'form',
                    'target': 'new',
                    'context': {
                        'default_action_type': 'refuse_entry',
                        'default_gate_entry_id': rec.id,
                    },
                }
            rec.write({
                'state': 'refused',
                'refusal_reason': reason,
            })
            rec.message_post(body=_('Entry refused. Reason: %s') % reason)
        return True

    def action_reset_to_expected(self):
        for rec in self:
            if rec.state in ('exited',):
                raise UserError(_('Cannot reset an exited gate entry.'))
            rec.write({'state': 'expected'})

    def action_create_weighbridge_ticket(self):
        self.ensure_one()
        return {
            'name': _('New Weighbridge Ticket'),
            'type': 'ir.actions.act_window',
            'res_model': 'weighbridge.ticket',
            'view_mode': 'form',
            'target': 'current',
            'context': {
                'default_gate_entry_id': self.id,
                'default_company_id': self.company_id.id,
            },
        }

    def action_view_tickets(self):
        self.ensure_one()
        return {
            'name': _('Weighbridge Tickets'),
            'type': 'ir.actions.act_window',
            'res_model': 'weighbridge.ticket',
            'view_mode': 'list,form',
            'domain': [('gate_entry_id', '=', self.id)],
            'context': {
                'default_gate_entry_id': self.id,
                'default_company_id': self.company_id.id,
            },
        }
