from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError



class StockPicking(models.Model):
    """Loads between collection centres and the plant, as standard Odoo transfers.

    A load travels in two steps, the standard way between two places:

    * a **Centre Dispatch** (internal transfer, centre location → *Centre Transit*): validating
      it means the load left the centre;
    * a **Centre Arrival** (internal transfer, *Centre Transit* → plant stock or another centre's
      location), created and reserved automatically when the dispatch is validated. Validating
      it with the quantity actually received means the load arrived.

    Sent minus received is the transit shrinkage: it is booked from transit to the inventory
    loss location, and beyond the tolerance an NCR is opened. The dispatch carries the load's
    figures (sent, received, shrinkage) so that reports and the dashboard read one record.
    """

    _inherit = 'stock.picking'

    fp_collection_role = fields.Selection(
        related="picking_type_id.fp_collection_role", store=True, string="Collection Role")
    # ------------------------------------------------------------------ route
    fp_centre_id = fields.Many2one(
        'fp.collection.centre', string='From Centre', index='btree_not_null', check_company=True, tracking=True,
        help='Collection centre the load leaves from.',
    )
    fp_destination_type = fields.Selection(
        [('plant', 'Plant'), ('centre', 'Another Centre')], string='Send To', default='plant', tracking=True,
        help='Plant: the load is received into the plant\'s stock. Another centre: the load is received at that '
             'centre (for example a bulk or chilling centre), which sends it on with a dispatch of its own.',
    )
    fp_dest_centre_id = fields.Many2one(
        'fp.collection.centre', string='To Centre', index='btree_not_null', check_company=True, tracking=True,
        domain="[('id', '!=', fp_centre_id)]",
    )
    fp_dest_warehouse_id = fields.Many2one(
        'stock.warehouse', string='To Plant', check_company=True, tracking=True,
        compute='_compute_fp_dest_warehouse_id', store=True, readonly=False, precompute=True,
    )
    fp_final_location_id = fields.Many2one(
        'stock.location', string='Final Destination', compute='_compute_fp_final_location_id', store=True,
        help='Location the load is received into by its Centre Arrival.',
    )
    fp_dispatch_picking_id = fields.Many2one(
        'stock.picking', string='Centre Dispatch', readonly=True, copy=False, index='btree_not_null',
        help='Dispatch this arrival receives.',
    )
    fp_arrival_picking_id = fields.Many2one(
        'stock.picking', string='Centre Arrival', readonly=True, copy=False, index='btree_not_null',
        help='Arrival created when this dispatch was validated.',
    )
    # ------------------------------------------------------------------ transport
    fp_vehicle_number = fields.Char(string='Vehicle', tracking=True)
    fp_driver_name = fields.Char(string='Driver')
    fp_driver_mobile = fields.Char(string='Driver Mobile')
    fp_seal_number = fields.Char(string='Seal No.')
    fp_temperature = fields.Float(string='Temperature (°C)')
    fp_gate_entry_enabled = fields.Boolean(related='company_id.fp_gate_entry_enabled')
    fp_gate_entry_id = fields.Many2one(
        'gate.entry', string='Plant Gate Entry', copy=False, check_company=True,
        domain="[('state', 'not in', ('cancelled', 'refused'))]",
        help='Gate entry of the vehicle at the plant. Its weighbridge net weight becomes the received quantity.',
    )
    # ------------------------------------------------------------------ load figures (on the dispatch)
    fp_product_id = fields.Many2one(
        'product.product', string='Collected Product', compute='_compute_fp_load', store=True, index='btree_not_null',
    )
    fp_uom_id = fields.Many2one(related='fp_product_id.uom_id', string='Product Unit')
    fp_load_state = fields.Selection(
        [('draft', 'Draft'), ('dispatched', 'In Transit'), ('received', 'Received'), ('cancelled', 'Cancelled')],
        string='Load Status', compute='_compute_fp_load', store=True, index=True,
    )
    fp_dispatch_date = fields.Datetime(
        string='Dispatched On', compute='_compute_fp_load', store=True,
        help='When the dispatch was validated; the scheduled date while it is a draft.',
    )
    fp_received_date = fields.Datetime(string='Received On', compute='_compute_fp_load', store=True)
    fp_dispatched_qty = fields.Float(
        string='Dispatched Quantity', digits='Product Unit', compute='_compute_fp_load', store=True,
    )
    fp_received_qty = fields.Float(string='Received Quantity', digits='Product Unit', compute='_compute_fp_load',
                                   store=True)
    fp_shrinkage_qty = fields.Float(string='Transit Shrinkage', digits='Product Unit', compute='_compute_fp_load',
                                    store=True)
    fp_shrinkage_percent = fields.Float(string='Shrinkage %', digits=(6, 3), compute='_compute_fp_load', store=True,
                                        aggregator='avg')
    fp_tolerance_percent = fields.Float(
        string='Tolerance %', digits=(6, 3), copy=False,
        default=lambda self: float(self.env['ir.config_parameter'].sudo().get_param(
            'fp_procurement.collection_shrinkage_tolerance', 0.5) or 0.5),
    )
    fp_over_tolerance = fields.Boolean(string='Over Tolerance', compute='_compute_fp_load', store=True)
    fp_ncr_id = fields.Many2one('fp.ncr', string='Shrinkage NCR', readonly=True, copy=False)
    fp_transit_days = fields.Float(string='Days in Transit', digits=(6, 1), compute='_compute_fp_transit_days')
    fp_average_rate = fields.Float(
        string='Average Farmer Rate', compute='_compute_fp_average_rate', digits='Product Price',
        help='Average farmer rate of this product at the sending centre over the 30 days before the dispatch: '
             'used to value the load.',
    )

    # ------------------------------------------------------------------ computes
    @api.depends('fp_centre_id', 'fp_destination_type')
    def _compute_fp_dest_warehouse_id(self):
        for picking in self:
            if picking.fp_destination_type == 'centre':
                picking.fp_dest_warehouse_id = False
            else:
                picking.fp_dest_warehouse_id = picking.fp_dest_warehouse_id or picking.fp_centre_id.warehouse_id

    @api.depends('fp_destination_type', 'fp_dest_centre_id.location_id', 'fp_dest_warehouse_id.lot_stock_id')
    def _compute_fp_final_location_id(self):
        for picking in self:
            if picking.fp_destination_type == 'centre':
                picking.fp_final_location_id = picking.fp_dest_centre_id.location_id
            else:
                picking.fp_final_location_id = picking.fp_dest_warehouse_id.lot_stock_id

    @api.depends('fp_collection_role', 'state', 'scheduled_date', 'date_done', 'move_ids.product_id',
                 'move_ids.quantity', 'move_ids.product_uom_qty', 'move_ids.state', 'fp_tolerance_percent',
                 'fp_arrival_picking_id.state', 'fp_arrival_picking_id.date_done',
                 'fp_arrival_picking_id.move_ids.quantity', 'fp_arrival_picking_id.move_ids.state')
    def _compute_fp_load(self):
        for picking in self:
            vals = dict.fromkeys(('fp_product_id', 'fp_load_state', 'fp_dispatch_date', 'fp_received_date'), False)
            vals.update(dict.fromkeys(('fp_dispatched_qty', 'fp_received_qty', 'fp_shrinkage_qty',
                                       'fp_shrinkage_percent'), 0.0), fp_over_tolerance=False)
            if picking.fp_collection_role == 'dispatch':
                moves = picking.move_ids.filtered(lambda m: m.state != 'cancel')
                arrival = picking.fp_arrival_picking_id
                vals['fp_product_id'] = moves[:1].product_id
                if picking.state == 'done':
                    dispatched = self._fp_done_qty(moves)
                    vals.update(fp_dispatched_qty=dispatched, fp_dispatch_date=picking.date_done)
                    if arrival.state == 'done':
                        received = self._fp_done_qty(arrival.move_ids)
                        shrinkage = dispatched - received
                        percent = shrinkage / dispatched * 100.0 if dispatched else 0.0
                        vals.update(fp_load_state='received', fp_received_qty=received, fp_shrinkage_qty=shrinkage,
                                    fp_shrinkage_percent=percent, fp_received_date=arrival.date_done,
                                    fp_over_tolerance=percent > picking.fp_tolerance_percent)
                    elif arrival.state == 'cancel':
                        vals['fp_load_state'] = 'cancelled'
                    else:
                        vals['fp_load_state'] = 'dispatched'
                elif picking.state == 'cancel':
                    vals['fp_load_state'] = 'cancelled'
                else:
                    vals.update(fp_load_state='draft', fp_dispatch_date=picking.scheduled_date,
                                fp_dispatched_qty=sum(moves.mapped('product_qty')))
            picking.update(vals)

    @api.model
    def _fp_done_qty(self, moves):
        """Quantity actually moved by the done ``moves``, in the product's unit."""
        return sum(m.product_uom._compute_quantity(m.quantity, m.product_id.uom_id)
                   for m in moves if m.state == 'done')

    @api.depends('fp_load_state', 'fp_dispatch_date', 'fp_received_date')
    def _compute_fp_transit_days(self):
        now = fields.Datetime.now()
        for picking in self:
            if picking.fp_load_state in ('dispatched', 'received') and picking.fp_dispatch_date:
                end = picking.fp_received_date or now
                picking.fp_transit_days = (end - picking.fp_dispatch_date).total_seconds() / 86400.0
            else:
                picking.fp_transit_days = 0.0

    @api.depends('fp_centre_id', 'fp_product_id', 'fp_dispatch_date')
    def _compute_fp_average_rate(self):
        Collection = self.env['fp.farmer.collection'].sudo()
        for picking in self:
            picking.fp_average_rate = 0.0
            if not (picking.fp_centre_id and picking.fp_product_id):
                continue
            day = (picking.fp_dispatch_date or fields.Datetime.now()).date()
            rows = Collection._read_group([
                ('centre_id', '=', picking.fp_centre_id.id), ('product_id', '=', picking.fp_product_id.id),
                ('state', 'in', ('confirmed', 'settled')),
                ('collection_date', '>', day - timedelta(days=30)), ('collection_date', '<=', day),
            ], aggregates=['quantity:sum', 'amount:sum'])
            qty, amount = rows[0] if rows else (0.0, 0.0)
            picking.fp_average_rate = amount / qty if qty else 0.0

    # ------------------------------------------------------------------ onchanges
    @api.onchange('picking_type_id', 'fp_centre_id')
    def _onchange_fp_centre_id(self):
        if self.fp_collection_role == 'dispatch':
            Stock = self.env['fp.collection.stock']
            if self.fp_centre_id:
                self.location_id = Stock._centre_location(self.fp_centre_id)
            self.location_dest_id = Stock._transit_location(self.company_id or self.env.company)

    @api.onchange('fp_destination_type')
    def _onchange_fp_destination_type(self):
        if self.fp_destination_type == 'plant':
            self.fp_dest_centre_id = False
        else:
            self.fp_dest_warehouse_id = False

    @api.onchange('fp_gate_entry_id')
    def _onchange_fp_gate_entry_id(self):
        entry = self.fp_gate_entry_id
        if not entry:
            return
        if not self.fp_vehicle_number:
            self.fp_vehicle_number = entry.vehicle_number
        moves = self.move_ids.filtered(lambda m: m.state not in ('done', 'cancel'))
        if entry.latest_net_weight and len(moves) == 1:
            moves.quantity = entry.latest_net_weight

    # ------------------------------------------------------------------ constraints
    @api.constrains('fp_collection_role', 'fp_destination_type', 'fp_dest_centre_id', 'fp_dest_warehouse_id',
                    'fp_centre_id')
    def _check_fp_route(self):
        for picking in self.filtered(lambda p: p.fp_collection_role == 'dispatch' and p.state != 'cancel'):
            if picking.fp_destination_type == 'centre':
                if picking.fp_dest_centre_id and picking.fp_dest_centre_id == picking.fp_centre_id:
                    raise ValidationError(_('A centre cannot send a load to itself.'))

    def _fp_check_dispatch(self):
        """A dispatch leaves a centre for one destination with one collected product."""
        Stock = self.env['fp.collection.stock']
        for picking in self:
            if not picking.fp_centre_id:
                raise UserError(_('Choose the centre %s leaves from.', picking.name))
            if picking.fp_destination_type == 'centre' and not picking.fp_dest_centre_id:
                raise UserError(_('Choose the centre %s is sent to.', picking.name))
            if picking.fp_destination_type != 'centre' and not picking.fp_dest_warehouse_id:
                raise UserError(_('Choose the plant %s is sent to.', picking.name))
            centre_location = Stock._centre_location(picking.fp_centre_id)
            if picking.location_id != centre_location:
                raise UserError(_('%(name)s must leave from the location of %(centre)s (%(location)s).',
                                  name=picking.name, centre=picking.fp_centre_id.display_name,
                                  location=centre_location.display_name))
            if picking.location_dest_id != Stock._transit_location(picking.company_id):
                raise UserError(_('%s must go to Centre Transit: its Centre Arrival receives it at the destination.',
                                  picking.name))
            products = picking.move_ids.filtered(lambda m: m.state != 'cancel').product_id
            if len(products) > 1:
                raise UserError(_('A centre dispatch carries one product. Create one dispatch per product (%s).',
                                  ', '.join(products.mapped('display_name'))))
            if products and not products.product_tmpl_id.fp_farmer_collectable:
                raise UserError(_('%s is not a product collected from farmers.', products.display_name))

    # ------------------------------------------------------------------ CRUD
    @api.model_create_multi
    def create(self, vals_list):
        pickings = super().create(vals_list)
        for picking in pickings.filtered(lambda p: p.fp_collection_role == 'dispatch' and p.fp_centre_id):
            # the form sets the locations through onchanges; make sure records created in code follow too
            Stock = self.env['fp.collection.stock']
            locations = {'location_id': Stock._centre_location(picking.fp_centre_id).id,
                         'location_dest_id': Stock._transit_location(picking.company_id).id}
            if picking.location_id.id != locations['location_id'] or \
                    picking.location_dest_id.id != locations['location_dest_id']:
                picking.write(locations)
        pickings.filtered('fp_gate_entry_id')._fp_link_gate_entry()
        return pickings

    def write(self, vals):
        res = super().write(vals)
        if vals.get('fp_gate_entry_id'):
            self._fp_link_gate_entry()
        return res

    def _fp_link_gate_entry(self):
        for picking in self:
            entry = picking.fp_gate_entry_id.sudo()
            if entry and entry.picking_id != picking:
                if entry.picking_id and entry.picking_id.state == 'done':
                    raise UserError(_('Gate entry %(entry)s is already used by %(picking)s.',
                                      entry=entry.name, picking=entry.picking_id.name))
                entry.picking_id = picking

    # ------------------------------------------------------------------ validation
    def button_validate(self):
        self.filtered(lambda p: p.fp_collection_role == 'dispatch' and p.state != 'done')._fp_check_dispatch()
        return super().button_validate()

    def _action_done(self):
        dispatches = self.filtered(lambda p: p.fp_collection_role == 'dispatch' and p.state != 'done')
        arrivals = self.filtered(lambda p: p.fp_collection_role == 'arrival' and p.state != 'done')
        res = super()._action_done()
        for picking in dispatches.filtered(lambda p: p.state == 'done' and not p.fp_arrival_picking_id):
            picking._fp_create_arrival()
        for picking in arrivals.filtered(lambda p: p.state == 'done'):
            picking._fp_book_shrinkage()
        return res

    def action_cancel(self):
        if any(p.fp_collection_role == 'arrival' and p.state != 'done' for p in self) and \
                not self.env.context.get('fp_cancel_arrival'):
            raise UserError(_('A Centre Arrival cannot be cancelled while its load is on the road. Receive it, or '
                              'return the load to the centre with Return on its Centre Dispatch.'))
        return super().action_cancel()

    def _fp_create_arrival(self):
        """Create the Centre Arrival of a validated dispatch, chained to its moves and reserved."""
        self.ensure_one()
        Stock = self.env['fp.collection.stock']
        if self.fp_destination_type == 'centre':
            warehouse = self.fp_dest_centre_id.warehouse_id
        else:
            warehouse = self.fp_dest_warehouse_id
        warehouse = warehouse or self.picking_type_id.warehouse_id
        arrival_type = Stock._picking_type(warehouse, 'arrival')
        transit = self.location_dest_id
        final = self.fp_final_location_id
        moves = self.move_ids.filtered(lambda m: m.state == 'done')
        arrival = self.sudo().create({
            'picking_type_id': arrival_type.id,
            'location_id': transit.id,
            'location_dest_id': final.id,
            'origin': self.name,
            'company_id': self.company_id.id,
            'fp_dispatch_picking_id': self.id,
            'fp_centre_id': self.fp_centre_id.id,
            'fp_destination_type': self.fp_destination_type,
            'fp_dest_centre_id': self.fp_dest_centre_id.id,
            'fp_dest_warehouse_id': self.fp_dest_warehouse_id.id,
            'fp_vehicle_number': self.fp_vehicle_number,
            'fp_driver_name': self.fp_driver_name,
            'fp_driver_mobile': self.fp_driver_mobile,
            'fp_seal_number': self.fp_seal_number,
            'fp_tolerance_percent': self.fp_tolerance_percent,
            'move_ids': [(0, 0, {
                'product_id': move.product_id.id,
                'product_uom_qty': move.quantity,
                'product_uom': move.product_uom.id,
                'location_id': transit.id,
                'location_dest_id': final.id,
                'move_orig_ids': [(4, move.id)],
                'company_id': self.company_id.id,
                'price_unit': move.price_unit,
            }) for move in moves],
        })
        arrival.action_confirm()
        arrival.action_assign()
        self.fp_arrival_picking_id = arrival
        self.message_post(body=_('Load on the road. %s receives it at the destination.', arrival.name))
        if self.fp_destination_type == 'centre' and self.fp_dest_centre_id.manager_id:
            arrival.activity_schedule(
                'mail.mail_activity_data_todo', user_id=self.fp_dest_centre_id.manager_id.id,
                summary=_('Receive the load from %s', self.fp_centre_id.display_name))
        return arrival

    def _fp_book_shrinkage(self):
        """Received less (or more) than was sent: book the difference against transit, NCR beyond tolerance."""
        self.ensure_one()
        dispatch = self.fp_dispatch_picking_id
        if not dispatch:
            return
        Stock = self.env['fp.collection.stock']
        transit = self.location_id
        for product in (dispatch.move_ids | self.move_ids).product_id:
            if not product.is_storable:
                continue
            loss = Stock._loss_location(product, self.company_id)
            sent = dict(Stock._lot_quantities(dispatch.move_ids.filtered(lambda m: m.product_id == product)))
            received = dict(Stock._lot_quantities(self.move_ids.filtered(lambda m: m.product_id == product)))
            uom = product.uom_id
            for lot in set(sent) | set(received):
                diff = sent.get(lot, 0.0) - received.get(lot, 0.0)
                if uom.compare(diff, 0.0) > 0:
                    Stock._book(transit, loss, product, diff, self.company_id, _('Shrinkage of %s', dispatch.name),
                                lots=[(lot, diff)] if lot else None)
                elif uom.compare(diff, 0.0) < 0:
                    Stock._book(loss, transit, product, -diff, self.company_id, _('Gain on %s', dispatch.name),
                                lots=[(lot, -diff)] if lot else None)
        if dispatch.fp_over_tolerance and not dispatch.fp_ncr_id:
            dispatch._fp_raise_shrinkage_ncr()

    def _fp_destination_name(self):
        self.ensure_one()
        if self.fp_destination_type == 'centre':
            return self.fp_dest_centre_id.display_name
        return self.fp_dest_warehouse_id.name

    def _fp_raise_shrinkage_ncr(self):
        self.ensure_one()
        severity = 'major' if self.fp_shrinkage_percent > 2 * self.fp_tolerance_percent else 'minor'
        ncr = self.env['fp.ncr'].sudo().create({
            'description': _(
                'Transit shrinkage on %(name)s from %(centre)s to %(dest)s: %(qty).2f %(uom)s (%(pct).2f %%), '
                'tolerance %(tol).2f %%.',
                name=self.name, centre=self.fp_centre_id.display_name, dest=self._fp_destination_name(),
                qty=self.fp_shrinkage_qty, uom=self.fp_uom_id.name, pct=self.fp_shrinkage_percent,
                tol=self.fp_tolerance_percent,
            ),
            'source': 'fp_procurement',
            'source_model': self._name,
            'source_res_id': self.id,
            'severity': severity,
            'plant_id': (self.fp_dest_warehouse_id or self.fp_dest_centre_id.warehouse_id
                         or self.fp_centre_id.warehouse_id).id,
            'company_id': self.company_id.id,
        })
        self.sudo().fp_ncr_id = ncr
        responsible = self.fp_centre_id.manager_id or self.env.user
        if self.fp_destination_type == 'centre' and self.fp_dest_centre_id.manager_id:
            # the receiving centre measured the loss; its in-charge follows up with the sender
            responsible = self.fp_dest_centre_id.manager_id
        self.activity_schedule(
            'mail.mail_activity_data_todo', user_id=responsible.id,
            summary=_('Investigate shrinkage over tolerance'),
            note=_('NCR %s was opened for this load.', ncr.name),
        )
        self.message_post(body=_('Shrinkage over tolerance: NCR %s opened.', ncr.name))

    # ------------------------------------------------------------------ buttons
    def action_fp_print_challan(self):
        return self.env.ref('fp_procurement.action_report_collection_dispatch').report_action(self)

    def action_fp_open_linked(self):
        self.ensure_one()
        target = self.fp_arrival_picking_id or self.fp_dispatch_picking_id
        return {'type': 'ir.actions.act_window', 'res_model': 'stock.picking', 'res_id': target.id,
                'view_mode': 'form', 'views': [[False, 'form']]}
