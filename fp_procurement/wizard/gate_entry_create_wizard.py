# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import Command, _, api, fields, models
from odoo.exceptions import UserError


class GateEntryCreateWizard(models.TransientModel):
    """Create the gate entries of a purchase order: the number of vehicles, then the number and driver of each."""
    _name = 'gate.entry.create.wizard'
    _description = 'Create Gate Entries'

    purchase_id = fields.Many2one('purchase.order', required=True, ondelete='cascade')
    vehicle_count = fields.Integer(string='Total Vehicles', default=1, required=True)
    line_ids = fields.One2many('gate.entry.create.wizard.line', 'wizard_id', string='Vehicles')

    @api.onchange('vehicle_count')
    def _onchange_vehicle_count(self):
        """One line per vehicle: lines are added or dropped from the end, what was typed stays."""
        count = max(self.vehicle_count or 0, 0)
        lines = self.line_ids
        if len(lines) > count:
            self.line_ids = lines[:count]
        elif len(lines) < count:
            new = self.env['gate.entry.create.wizard.line']
            for _i in range(count - len(lines)):
                new |= self.env['gate.entry.create.wizard.line'].new({})
            self.line_ids = lines | new

    def action_confirm(self):
        self.ensure_one()
        if self.vehicle_count < 1:
            raise UserError(_('Enter at least one vehicle.'))
        lines = self.line_ids
        if len(lines) != self.vehicle_count:
            raise UserError(_('Enter the vehicle number and driver of each of the %s vehicles.', self.vehicle_count))
        Entry = self.env['gate.entry']
        numbers = []
        for line in lines:
            if not (line.vehicle_number or '').strip() or not (line.driver_name or '').strip():
                raise UserError(_('Enter the vehicle number and the driver name of every vehicle.'))
            number = Entry._normalize_vehicle_number(line.vehicle_number)
            if number in numbers:
                raise UserError(_('Vehicle %s is entered twice.', number))
            numbers.append(number)
        order = self.purchase_id
        po_lines = order.order_line.filtered(lambda l: not l.display_type)
        open_picking = order.picking_ids.filtered(lambda p: p.state not in ('done', 'cancel'))[:1]
        total = sum(po_lines.mapped('product_qty'))
        entries = Entry.create([{
            'purchase_id': order.id,
            'partner_id': order.partner_id.id,
            'vehicle_number': number,
            'driver_name': line.driver_name.strip(),
            'material_description': ', '.join(
                f'{l.product_id.display_name} ({l.product_qty} {l.product_uom_id.name})' for l in po_lines),
            'declared_qty': total / len(lines),  # the order quantity is shared by the vehicles
            'picking_id': open_picking.id or False,
            'company_id': order.company_id.id,
        } for number, line in zip(numbers, lines)])
        action = {'type': 'ir.actions.act_window', 'res_model': 'gate.entry', 'target': 'current'}
        if len(entries) == 1:
            return {**action, 'name': _('Gate Entry'), 'view_mode': 'form', 'res_id': entries.id}
        return {**action, 'name': _('Gate Entries'), 'view_mode': 'list,form', 'domain': [('id', 'in', entries.ids)]}


class GateEntryCreateWizardLine(models.TransientModel):
    _name = 'gate.entry.create.wizard.line'
    _description = 'Vehicle of the Create Gate Entries Wizard'

    wizard_id = fields.Many2one('gate.entry.create.wizard', required=True, ondelete='cascade')
    vehicle_number = fields.Char(string='Vehicle Number')
    driver_name = fields.Char(string='Driver Name')

    @api.onchange('vehicle_number')
    def _onchange_vehicle_number(self):
        if self.vehicle_number:  # same format as a gate entry: upper case, no spaces
            self.vehicle_number = self.env['gate.entry']._normalize_vehicle_number(self.vehicle_number)
