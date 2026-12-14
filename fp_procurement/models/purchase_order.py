from odoo import _, api, fields, models


class PurchaseOrder(models.Model):
    _inherit = 'purchase.order'

    gate_entry_ids = fields.One2many(
        comodel_name='gate.entry',
        inverse_name='purchase_id',
        string='Gate Entries',
    )
    gate_entry_count = fields.Integer(
        string='Gate Entry Count',
        compute='_compute_gate_entry_count',
    )

    @api.depends('gate_entry_ids')
    def _compute_gate_entry_count(self):
        for order in self:
            order.gate_entry_count = len(order.gate_entry_ids)

    def action_create_gate_entry(self):
        self.ensure_one()
        lines = self.order_line.filtered(lambda l: not l.display_type)
        material_desc = ', '.join(
            f'{line.product_id.display_name} ({line.product_qty} {line.uom_id.name})'
            for line in lines
        )
        open_picking = self.picking_ids.filtered(lambda p: p.state not in ('done', 'cancel'))[:1]
        return {
            'name': _('New Gate Entry'),
            'type': 'ir.actions.act_window',
            'res_model': 'gate.entry',
            'view_mode': 'form',
            'target': 'current',
            'context': {
                'default_purchase_id': self.id,
                'default_partner_id': self.partner_id.id,
                'default_material_description': material_desc,
                'default_declared_qty': sum(lines.mapped('product_qty')),
                'default_picking_id': open_picking.id if open_picking else False,
                'default_company_id': self.company_id.id,
            },
        }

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
