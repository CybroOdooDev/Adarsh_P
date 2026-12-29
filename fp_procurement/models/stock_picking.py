from odoo import _, api, fields, models
from odoo.exceptions import UserError


class StockMove(models.Model):
    _inherit = 'stock.move'

    rejected_qty = fields.Float(
        string='Rejected Qty',
        digits='Product Unit of Measure',
        default=0.0,
        copy=False,
        help='Quantity rejected during partial acceptance at receipt. What was rejected at the carcass inspection or '
             'the animal health check is filled in by itself.',
    )
    rejection_reason = fields.Char(
        string='Rejection Reason',
        copy=False,
        help='Reason for rejecting this quantity.',
    )
    fp_inspection_rejected_qty = fields.Float(
        string='Rejected at the Inspection', digits='Product Unit of Measure', readonly=True, copy=False,
        help='The part of the rejected quantity that was rejected before the receipt. It is disposed of and never '
             'comes into stock, so it is not returned to the vendor.')

    def _fp_returnable_qty(self):
        self.ensure_one()
        return max(self.rejected_qty - self.fp_inspection_rejected_qty, 0.0)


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

    def _prepare_intake_grading_vals(self, product):
        self.ensure_one()
        po = self.purchase_id if 'purchase_id' in self._fields else False
        base_price = 0.0
        if po:
            po_line = po.order_line.filtered(lambda l: l.product_id == product)[:1]
            base_price = po_line.price_unit if po_line else 0.0
        chart = self.env['intake.rate.chart']._find_chart(product, self.partner_id)
        return {
            'picking_id': self.id,
            'purchase_id': po.id if po else False,
            'partner_id': self.partner_id.id,
            'product_id': product.id,
            'rate_chart_id': chart.id if chart else False,
            'base_price': base_price,
            'company_id': self.company_id.id,
        }

    def action_create_intake_grading(self):
        self.ensure_one()
        products = self.move_ids.product_id
        if len(products) <= 1:
            vals = self._prepare_intake_grading_vals(products) if products else {}
            return {
                'name': _('New Intake Grading'),
                'type': 'ir.actions.act_window',
                'res_model': 'intake.grading',
                'view_mode': 'form',
                'target': 'current',
                'context': {f'default_{k}': v for k, v in vals.items()},
            }
        # Multi-product receipt: one draft grading per product not already being graded
        existing = self.intake_grading_ids.filtered(lambda g: g.state != 'rejected').product_id
        gradings = self.env['intake.grading'].create([
            self._prepare_intake_grading_vals(product) for product in products - existing
        ])
        gradings |= self.intake_grading_ids
        return {
            'name': _('Intake Gradings'),
            'type': 'ir.actions.act_window',
            'res_model': 'intake.grading',
            'view_mode': 'list,form',
            'domain': [('id', 'in', gradings.ids)],
            'context': {'default_picking_id': self.id, 'default_partner_id': self.partner_id.id},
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

    @api.depends('move_ids.rejected_qty', 'move_ids.fp_inspection_rejected_qty')
    def _compute_has_rejected_qty(self):
        for picking in self:
            picking.has_rejected_qty = any(m._fp_returnable_qty() > 0 for m in picking.move_ids)

    def action_return_rejected_qty(self):
        self.ensure_one()
        if self.state != 'done':
            raise UserError(_('Rejected quantities can only be returned once the receipt is done.'))
        if self.return_picking_id:
            raise UserError(_(
                'A return %s has already been created for this receipt.',
                self.return_picking_id.name,
            ))
        rejected_moves = self.move_ids.filtered(lambda m: m._fp_returnable_qty() > 0)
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
                'product_uom_qty': m._fp_returnable_qty(),
                'location_id': self.location_dest_id.id,
                'location_dest_id': supplier_loc.id,
            }) for m in rejected_moves],
        })
        self.return_picking_id = return_picking.id
        reasons = ', '.join(
            f'{m.product_id.display_name}: {m._fp_returnable_qty()} ({m.rejection_reason or "Rejected"})'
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
        for picking in self.filtered(lambda p: p.picking_type_code == 'incoming'):
            for order in picking.move_ids.purchase_line_id.order_id:
                order._fp_set_rejected_quantity()
            # A line with nothing on it that is still marked as picked would be the only one Odoo looks at: it then
            # refuses a "zero quantity transfer" instead of asking for a backorder.
            moves = picking.move_ids.filtered(lambda m: m.state not in ('done', 'cancel'))
            empty = moves.filtered(lambda m: m.picked and m.product_uom.is_zero(m.quantity))
            if empty and moves - empty:
                empty.picked = False
        nothing = self.filtered(lambda p: p._fp_all_rejected())
        for picking in nothing:
            picking.message_post(body=_('Nothing is received: all of it was rejected at the carcass inspection.'))
            picking.action_cancel()
        return super(StockPicking, self - nothing).button_validate() if self - nothing else True

    def _fp_all_rejected(self):
        """A receipt of only rejected meat: there is nothing to receive, so validating it closes it."""
        self.ensure_one()
        moves = self.move_ids.filtered(lambda m: m.state not in ('done', 'cancel'))
        if self.picking_type_code != 'incoming' or self.backorder_id or not moves or any(moves.mapped('quantity')):
            return False
        for move in moves:
            order = move.purchase_line_id.order_id
            if not order or not (move.product_id in order._fp_rejected_meat() or (
                    move.product_id.fp_is_animal and order._fp_accepted_quantity(move.product_id) == 0)):
                return False
        return True

    def _create_backorder(self, backorder_moves=None):
        """A line that was rejected as a whole goes to the backorder, for its replacement. What was rejected stays on
        the receipt it came with."""
        rejected = [(move, move.picking_id) for move in self.move_ids
                    if move.picking_code == 'incoming' and move.rejected_qty and not move.quantity]
        res = super()._create_backorder(backorder_moves=backorder_moves)
        for move, picking in rejected:
            if move.picking_id == picking or picking.state != 'done':
                continue
            values = {name: move[name] for name in ('rejected_qty', 'rejection_reason', 'fp_inspection_rejected_qty')}
            move.write({'rejected_qty': 0.0, 'rejection_reason': False, 'fp_inspection_rejected_qty': 0.0})
            line = move.copy({**values, 'picking_id': False, 'purchase_line_id': move.purchase_line_id.id})
            line._action_cancel()  # first: a line added to a finished receipt would count as received
            line.picking_id = picking
        return res

    def _action_done(self):
        res = super()._action_done()
        for picking in self.sudo().filtered(lambda p: p.state == 'done' and p.picking_type_code == 'incoming'):
            for order in picking.move_ids.purchase_line_id.order_id:
                order._fp_link_received_lots(picking)
        return res


class StockMove(models.Model):
    _inherit = 'stock.move'

    def _fp_create_receipt_lot(self):
        """The lot of meat is entered on the receipt, also when a quality check of the receipt covers it."""
        return super(StockMove, self.filtered(
            lambda m: not (m.product_id.fp_is_meat and m.company_id.fp_carcass_enabled)))._fp_create_receipt_lot()
