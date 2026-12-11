from odoo import _, api, fields, models
from odoo.exceptions import UserError


class StockMove(models.Model):
    _inherit = 'stock.move'

    rejected_qty = fields.Float(
        string='Rejected Qty',
        digits='Product Unit of Measure',
        default=0.0,
        help='Quantity rejected during partial acceptance at receipt.',
    )
    rejection_reason = fields.Char(
        string='Rejection Reason',
        help='Reason for rejecting this quantity.',
    )


class StockPicking(models.Model):
    _inherit = 'stock.picking'

    weighbridge_net_weight = fields.Float(
        string='Weighbridge Net Weight (kg)',
        digits=(12, 2),
        readonly=True,
        copy=False,
        help='Informational net weight (kg) from the latest validated weighbridge ticket.',
    )
    gate_entry_ids = fields.One2many(
        comodel_name='gate.entry',
        inverse_name='picking_id',
        string='Gate Entries',
        help='Gate entries linked to this stock picking.',
    )
    has_rejected_qty = fields.Boolean(
        string='Has Rejected Qty',
        compute='_compute_has_rejected_qty',
    )
    return_picking_id = fields.Many2one(
        comodel_name='stock.picking',
        string='Rejected Return Picking',
        readonly=True,
        copy=False,
    )
    intake_grading_ids = fields.One2many(
        comodel_name='intake.grading',
        inverse_name='picking_id',
        string='Intake Gradings',
    )
    intake_grading_count = fields.Integer(
        string='Grading Count',
        compute='_compute_intake_grading_count',
    )

    @api.depends('intake_grading_ids')
    def _compute_intake_grading_count(self):
        for picking in self:
            picking.intake_grading_count = len(picking.intake_grading_ids)

    def action_create_intake_grading(self):
        self.ensure_one()
        move = self.move_ids[:1]
        product = move.product_id if move else False
        po = self.purchase_id if 'purchase_id' in self._fields else False
        base_price = 0.0
        if po and product:
            po_line = po.order_line.filtered(lambda l: l.product_id == product)[:1]
            base_price = po_line.price_unit if po_line else 0.0
        chart = self.env['intake.rate.chart']._find_chart(product, self.partner_id) if product else False
        return {
            'name': _('New Intake Grading'),
            'type': 'ir.actions.act_window',
            'res_model': 'intake.grading',
            'view_mode': 'form',
            'target': 'current',
            'context': {
                'default_picking_id': self.id,
                'default_purchase_id': po.id if po else False,
                'default_partner_id': self.partner_id.id,
                'default_product_id': product.id if product else False,
                'default_rate_chart_id': chart.id if chart else False,
                'default_base_price': base_price,
                'default_company_id': self.company_id.id,
            },
        }

    def action_view_intake_gradings(self):
        self.ensure_one()
        return {
            'name': _('Intake Gradings'),
            'type': 'ir.actions.act_window',
            'res_model': 'intake.grading',
            'view_mode': 'list,form',
            'domain': [('picking_id', '=', self.id)],
            'context': {'default_picking_id': self.id, 'default_partner_id': self.partner_id.id},
        }

    @api.depends('move_ids.rejected_qty')
    def _compute_has_rejected_qty(self):
        for picking in self:
            picking.has_rejected_qty = any(m.rejected_qty > 0 for m in picking.move_ids)

    def action_return_rejected_qty(self):
        self.ensure_one()
        rejected_moves = self.move_ids.filtered(lambda m: m.rejected_qty > 0)
        if not rejected_moves:
            raise UserError(_('No rejected quantities found on this receipt.'))
        return_type = self.picking_type_id.return_picking_type_id or self.env.ref('stock.picking_type_out')
        supplier_loc = self.env.ref('stock.stock_location_suppliers')
        return_picking = self.env['stock.picking'].create({
            'partner_id': self.partner_id.id,
            'picking_type_id': return_type.id,
            'location_id': self.location_dest_id.id,
            'location_dest_id': supplier_loc.id,
            'origin': _('Return of %s') % self.name,
            'move_ids': [(0, 0, {
                'product_id': m.product_id.id,
                'product_uom_qty': m.rejected_qty,
                'location_id': self.location_dest_id.id,
                'location_dest_id': supplier_loc.id,
            }) for m in rejected_moves],
        })
        self.return_picking_id = return_picking.id
        reasons = ', '.join(
            f'{m.product_id.display_name}: {m.rejected_qty} ({m.rejection_reason or "Rejected"})'
            for m in rejected_moves
        )
        self.env['arrival.ncr'].sudo().create({
            'gate_entry_id': self.gate_entry_ids[:1].id if self.gate_entry_ids else False,
            'reason': _('Partial acceptance rejection on %s: %s') % (self.name, reasons),
        })
        self.message_post(body=_('Created return picking %s for rejected quantities: %s') % (return_picking.name, reasons))
        return {
            'name': _('Return Picking'),
            'type': 'ir.actions.act_window',
            'res_model': 'stock.picking',
            'res_id': return_picking.id,
            'view_mode': 'form',
            'target': 'current',
        }

    def button_validate(self):
        # NOTE: An fp_base 'receipt' gate event would replace this hook check.
        hooks = self.env['arrival.hooks']
        for picking in self:
            blocking_messages = hooks.check_receipt_rules(picking)
            if blocking_messages:
                raise UserError('\n'.join(blocking_messages))
        return super().button_validate()
