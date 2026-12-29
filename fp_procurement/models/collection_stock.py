from odoo import _, api, fields, models
from odoo.exceptions import UserError


class StockLocation(models.Model):
    _inherit = 'stock.location'

    fp_collection_centre_id = fields.Many2one(
        'fp.collection.centre', string='Collection Centre', index='btree_not_null', copy=False,
        help='Collection centre whose stock this location holds.',
    )
    fp_centre_role = fields.Selection(
        [('root', 'Collection Centres'), ('transit', 'Centre Transit')], copy=False,
        help='Parent of the centre locations, or the transit location of loads on the road.',
    )


class StockPickingType(models.Model):
    _inherit = 'stock.picking.type'

    fp_collection_role = fields.Selection(
        [('collection', 'Farmer Collection'), ('dispatch', 'Centre Dispatch'), ('arrival', 'Centre Arrival'),
         ('transfer', 'Centre Transfer (old)')], copy=False,
        help='Operation type of the farmer collection flow: receipt of farmer deliveries at a centre, a load '
             'leaving a centre (into Centre Transit), or a load arriving at the plant or another centre.',
    )


class StockMove(models.Model):
    _inherit = 'stock.move'

    fp_collection_id = fields.Many2one(
        'fp.farmer.collection', string='Farmer Collection', index='btree_not_null', copy=False, readonly=True,
    )

    def _prepare_merge_moves_distinct_fields(self):
        # one move per farmer delivery: never merge two collections into one move
        return super()._prepare_merge_moves_distinct_fields() + ['fp_collection_id']


class FpCollectionStock(models.AbstractModel):
    """Stock bookings of the farmer collection flow.

    Every centre has an internal location under *Collection Centres*; loads on the road
    sit in the company's *Centre Transit* location. Collections enter the centre location
    from the vendor location; loads move centre → transit → centre or plant with standard
    transfers (Centre Dispatch, Centre Arrival), and transit shrinkage goes to the inventory
    loss location.
    Bookings are done as superuser: clerks have no stock rights, the business documents
    carry the access control.
    """

    _name = 'fp.collection.stock'
    _description = 'Farmer Collection Stock Helper'

    # ------------------------------------------------------------------ locations
    @api.model
    def _root_location(self, company):
        Location = self.env['stock.location'].sudo().with_context(active_test=False)
        root = Location.search([('fp_centre_role', '=', 'root'), ('company_id', '=', company.id)], limit=1)
        if not root:
            root = Location.create({
                'name': _('Collection Centres'), 'usage': 'view', 'company_id': company.id, 'fp_centre_role': 'root',
            })
        return root

    @api.model
    def _transit_location(self, company):
        Location = self.env['stock.location'].sudo().with_context(active_test=False)
        transit = Location.search([('fp_centre_role', '=', 'transit'), ('company_id', '=', company.id)], limit=1)
        if not transit:
            transit = Location.create({
                'name': _('Centre Transit'), 'usage': 'transit', 'company_id': company.id,
                'location_id': self._root_location(company).id, 'fp_centre_role': 'transit',
            })
        return transit

    @api.model
    def _centre_location(self, centre):
        centre = centre.sudo()
        if not centre.location_id:
            centre.location_id = self.env['stock.location'].sudo().create({
                'name': centre.code or centre.name, 'usage': 'internal', 'company_id': centre.company_id.id,
                'location_id': self._root_location(centre.company_id).id, 'fp_collection_centre_id': centre.id,
            })
        return centre.location_id

    @api.model
    def _loss_location(self, product, company):
        location = product.with_company(company).property_stock_inventory
        if not location:
            location = self.env['stock.location'].sudo().search([
                ('usage', '=', 'inventory'), ('company_id', 'in', (company.id, False))], limit=1)
        if not location:
            raise UserError(_('No inventory loss location is configured for %s.', company.name))
        return location

    @api.model
    def _supplier_location(self):
        return self.env.ref('stock.stock_location_suppliers')

    @api.model
    def _picking_type(self, warehouse, role):
        PickingType = self.env['stock.picking.type'].sudo().with_context(active_test=False)
        picking_type = PickingType.search(
            [('warehouse_id', '=', warehouse.id), ('fp_collection_role', '=', role)], limit=1)
        if picking_type:
            return picking_type
        if role == 'collection':
            vals = {
                'name': _('Farmer Collections'), 'code': 'incoming', 'sequence_code': 'FCOL',
                'default_location_src_id': self._supplier_location().id,
                'default_location_dest_id': warehouse.lot_stock_id.id,
            }
        elif role == 'dispatch':
            transit = self._transit_location(warehouse.company_id)
            vals = {
                'name': _('Centre Dispatches'), 'code': 'internal', 'sequence_code': 'CDS',
                'default_location_src_id': transit.id, 'default_location_dest_id': transit.id,
                'create_backorder': 'never', 'sequence': 90,
            }
        elif role == 'arrival':
            transit = self._transit_location(warehouse.company_id)
            vals = {
                'name': _('Centre Arrivals'), 'code': 'internal', 'sequence_code': 'CAR',
                'default_location_src_id': transit.id, 'default_location_dest_id': warehouse.lot_stock_id.id,
                'create_backorder': 'never', 'sequence': 91,
            }
        else:
            raise UserError(_('Unknown operation type role %s.', role))
        vals.update({'warehouse_id': warehouse.id, 'company_id': warehouse.company_id.id, 'fp_collection_role': role})
        return PickingType.create(vals)

    @api.model
    def _setup_transfer_types(self):
        """Centre Dispatch and Centre Arrival operation types for every warehouse used by a centre.

        Called on install and upgrade, and when a centre gets a warehouse. The operation types of
        the old dispatch flow (Centre Transfers) are archived.
        """
        PickingType = self.env['stock.picking.type'].sudo().with_context(active_test=False)
        PickingType.search([('fp_collection_role', '=', 'transfer'), ('active', '=', True)]).active = False
        centres = self.env['fp.collection.centre'].sudo().with_context(active_test=False).search([])
        for centre in centres:
            self._centre_location(centre)
        for warehouse in centres.warehouse_id:
            for role in ('dispatch', 'arrival'):
                self._picking_type(warehouse, role)
        return True

    # ------------------------------------------------------------------ bookings
    @api.model
    def _lot(self, product, name, company):
        Lot = self.env['stock.lot'].sudo()
        lot = Lot.search([('name', '=', name), ('product_id', '=', product.id), ('company_id', '=', company.id)],
                         limit=1)
        return lot or Lot.create({'name': name, 'product_id': product.id, 'company_id': company.id})

    @api.model
    def _lot_quantities(self, moves):
        """[(lot, qty)] of done moves, in product unit; one entry with an empty lot when untracked."""
        result = {}
        for line in moves.filtered(lambda m: m.state == 'done').move_line_ids:
            result[line.lot_id] = result.get(line.lot_id, 0.0) + line.quantity_product_uom
        return list(result.items())

    @api.model
    def _split(self, lot_qtys, qty, uom):
        """Take ``qty`` from ``lot_qtys`` in order: returns (taken, rest), both [(lot, qty)]."""
        taken, rest = [], []
        for lot, available in lot_qtys:
            part = min(available, qty) if uom.compare(qty, 0.0) > 0 else 0.0
            if uom.compare(part, 0.0) > 0:
                taken.append((lot, part))
                qty -= part
            if uom.compare(available - part, 0.0) > 0:
                rest.append((lot, available - part))
        if uom.compare(qty, 0.0) > 0:
            # more than recorded (gain or rounding): add it to the last lot
            last = taken[-1][0] if taken else (lot_qtys[-1][0] if lot_qtys else self.env['stock.lot'])
            taken.append((last, qty))
        return taken, rest

    @api.model
    def _book(self, src, dest, product, qty, company, origin, picking_type=None, lots=None, lot_name=None,
              price_unit=0.0, move_vals=None, validate=True, picking=None):
        """Book ``qty`` of ``product`` from ``src`` to ``dest`` and validate it.

        With ``picking_type`` the move is put in ``picking`` (or a new picking), otherwise it is a plain move
        (losses and gains). ``lots`` ([(lot, qty)]) says which lots move when the product is
        lot-tracked; stock coming from a vendor or inventory location gets lot ``lot_name``.
        Untracked stock is taken as is, even if that leaves the location negative, so the
        books follow what was physically measured. Returns the moves (empty when the product
        is not storable or the quantity is zero).
        """
        Move = self.env['stock.move'].sudo()
        uom = product.uom_id
        if not product.is_storable or uom.compare(qty, 0.0) <= 0:
            return Move
        if product.tracking == 'serial':
            raise UserError(_('Serial-tracked products cannot be collected from farmers (%s).', product.display_name))
        picking = picking or self.env['stock.picking']
        if picking_type and not picking:
            picking = self.env['stock.picking'].sudo().create({
                'picking_type_id': picking_type.id, 'location_id': src.id, 'location_dest_id': dest.id,
                'origin': origin, 'company_id': company.id,
            })
        vals = {
            'product_id': product.id, 'product_uom_qty': qty, 'product_uom': product.uom_id.id,
            'location_id': src.id, 'location_dest_id': dest.id, 'picking_id': picking.id,
            'company_id': company.id, 'origin': origin, 'price_unit': price_unit,
            'picking_type_id': picking_type.id if picking_type else False,
        }
        vals.update(move_vals or {})
        move = Move.create(vals)
        move._action_confirm()
        lots = [(lot, lot_qty) for lot, lot_qty in (lots or []) if lot]
        if product.tracking == 'lot':
            if src.should_bypass_reservation() and not lots:
                lots = [(self._lot(product, lot_name or origin, company), qty)]
            elif not lots:
                move._action_assign()
                if uom.compare(move.quantity, qty) < 0:
                    raise UserError(_(
                        'Only %(available)s %(uom)s of %(product)s is in stock at %(location)s, %(needed)s is needed.',
                        available=move.quantity, uom=product.uom_id.name, product=product.display_name,
                        location=src.display_name, needed=qty,
                    ))
            if lots:
                move.move_line_ids.unlink()
                self.env['stock.move.line'].sudo().create([{
                    'move_id': move.id, 'picking_id': picking.id, 'product_id': product.id,
                    'product_uom_id': product.uom_id.id, 'location_id': src.id, 'location_dest_id': dest.id,
                    'lot_id': lot.id, 'quantity': lot_qty, 'company_id': company.id,
                } for lot, lot_qty in lots if lot and uom.compare(lot_qty, 0.0) > 0])
        else:
            move.quantity = qty
        move.picked = True
        if validate:
            move._action_done()
            if move.state != 'done':
                raise UserError(_('The stock move of %s could not be validated.', origin))
        return move
