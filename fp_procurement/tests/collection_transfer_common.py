"""Test helpers: send and receive centre loads as Centre Dispatch / Centre Arrival transfers."""


def new_dispatch(env, centre, product, qty, dest_centre=None, warehouse=None, user=None, validate=True, **vals):
    """A Centre Dispatch of ``qty`` from ``centre`` to ``dest_centre`` (or the plant ``warehouse``)."""
    Stock = env['fp.collection.stock']
    warehouse = warehouse or centre.warehouse_id
    picking_type = Stock._picking_type(centre.warehouse_id, 'dispatch')
    source = Stock._centre_location(centre)
    transit = Stock._transit_location(env.company)
    Picking = env['stock.picking'].with_user(user) if user else env['stock.picking']
    picking = Picking.create({
        'picking_type_id': picking_type.id,
        'fp_centre_id': centre.id,
        'fp_destination_type': 'centre' if dest_centre else 'plant',
        'fp_dest_centre_id': dest_centre.id if dest_centre else False,
        'fp_dest_warehouse_id': False if dest_centre else warehouse.id,
        'location_id': source.id,
        'location_dest_id': transit.id,
        'move_ids': [(0, 0, {
            'product_id': product.id, 'product_uom_qty': qty, 'product_uom': product.uom_id.id,
            'location_id': source.id, 'location_dest_id': transit.id,
        })],
        **vals,
    })
    if validate:
        send(picking, qty)
    return picking


def send(picking, qty=None):
    picking.action_confirm()
    picking.action_assign()
    if qty is not None and picking.move_ids.product_id.tracking != 'lot':
        picking.move_ids.quantity = qty
    picking.move_ids.picked = True
    res = picking.button_validate()
    assert res is True, res
    return picking


def receive(dispatch, qty, user=None):
    """Validate the Centre Arrival of ``dispatch`` with the received ``qty``."""
    arrival = dispatch.fp_arrival_picking_id
    if user:
        arrival = arrival.with_user(user)
    move = arrival.move_ids
    if move.product_id.tracking == 'lot':
        # take the shortfall off the last lot line
        diff = move.quantity - qty
        for line in move.move_line_ids.sorted('id', reverse=True):
            cut = min(diff, line.quantity)
            line.quantity -= cut
            diff -= cut
    else:
        move.quantity = qty
    move.picked = True
    res = arrival.button_validate()
    assert res is True, res
    return arrival
