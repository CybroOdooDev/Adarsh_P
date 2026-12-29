from ast import literal_eval
from datetime import date

from odoo.exceptions import UserError, ValidationError
from odoo.tests import tagged
from odoo.tests.common import TransactionCase

from .collection_transfer_common import new_dispatch, receive


@tagged('post_install', '-at_install')
class TestCentreTransfer(TransactionCase):
    """Village centre -> bulk (chilling) centre -> plant with standard two-step transfers."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        cls.today = date.today()
        cls.warehouse = env['stock.warehouse'].search([('company_id', '=', env.company.id)], limit=1)
        cls.shift = env.ref('fp_procurement.collection_shift_morning')
        cls.product = env['product.product'].create({
            'name': 'Transfer Milk', 'type': 'consu', 'is_storable': True, 'purchase_ok': True,
            'fp_farmer_collectable': True, 'supplier_taxes_id': [(6, 0, [])],
        })
        Centre = env['fp.collection.centre']
        cls.village = Centre.create({'name': 'Village Point', 'code': 'VP1', 'warehouse_id': cls.warehouse.id})
        cls.bulk = Centre.create({
            'name': 'Bulk Chilling Centre', 'code': 'BC1', 'warehouse_id': cls.warehouse.id,
            'centre_type': 'chilling',
        })
        Partner = env['res.partner']
        cls.village_farmer = Partner.create({'name': 'Village Farmer', 'is_farmer': True,
                                             'collection_centre_id': cls.village.id})
        cls.bulk_farmer = Partner.create({'name': 'Bulk Farmer', 'is_farmer': True,
                                          'collection_centre_id': cls.bulk.id})
        (cls.village_farmer | cls.bulk_farmer).action_farmer_activate()
        cls.product.standard_price = 40.0
        cls.Stock = env['fp.collection.stock']
        cls.transit = cls.Stock._transit_location(env.company)

    def _collect(self, centre, farmer, qty, product=None):
        collection = self.env['fp.farmer.collection'].create({
            'collection_date': self.today, 'shift_id': self.shift.id, 'centre_id': centre.id,
            'farmer_id': farmer.id, 'product_id': (product or self.product).id, 'quantity': qty,
        })
        collection.action_confirm()
        return collection

    def _qty(self, location, product=None, lot=None):
        quants = self.env['stock.quant'].search([
            ('location_id', '=', location.id), ('product_id', '=', (product or self.product).id),
        ] + ([('lot_id', '=', lot.id)] if lot else []))
        return sum(quants.mapped('quantity'))

    def test_operation_types(self):
        dispatch_type = self.Stock._picking_type(self.warehouse, 'dispatch')
        arrival_type = self.Stock._picking_type(self.warehouse, 'arrival')
        self.assertEqual((dispatch_type.code, arrival_type.code), ('internal', 'internal'))
        self.assertEqual(dispatch_type.create_backorder, 'never')
        self.assertEqual(dispatch_type.default_location_dest_id, self.transit)
        self.assertEqual(arrival_type.default_location_src_id, self.transit)

    def test_village_to_bulk_to_plant(self):
        village_col = self._collect(self.village, self.village_farmer, 100)
        self._collect(self.bulk, self.bulk_farmer, 50)
        loss = self.Stock._loss_location(self.product, self.env.company)
        plant = self.warehouse.lot_stock_id
        self.assertTrue(village_col.stock_booked)
        self.assertEqual(self._qty(self.village.location_id), 100)
        self.assertAlmostEqual(self.village.pending_dispatch_qty, 100)

        # village point -> bulk centre: the dispatch puts the load in transit and creates its arrival
        transfer = new_dispatch(self.env, self.village, self.product, 100, dest_centre=self.bulk)
        self.assertEqual(transfer.state, 'done')
        self.assertEqual(transfer.fp_load_state, 'dispatched')
        self.assertEqual(self._qty(self.village.location_id), 0)
        self.assertEqual(self._qty(self.transit), 100, 'the load is in transit, not yet at the bulk centre')
        self.assertEqual(self._qty(self.bulk.location_id), 50)
        arrival = transfer.fp_arrival_picking_id
        self.assertEqual(arrival.state, 'assigned', 'the arrival is reserved on the load in transit')
        self.assertEqual(arrival.fp_collection_role, 'arrival')
        self.assertEqual(arrival.location_id, self.transit)
        self.assertEqual(arrival.location_dest_id, self.bulk.location_id)
        self.assertEqual(arrival.fp_dispatch_picking_id, transfer)
        with self.assertRaises(UserError):
            arrival.action_cancel()

        # 99 of 100 arrive: 1 % shrinkage, over the 0.5 % tolerance
        receive(transfer, 99)
        self.assertEqual(arrival.state, 'done')
        self.assertEqual(transfer.fp_load_state, 'received')
        self.assertEqual(self._qty(self.transit), 0)
        self.assertEqual(self._qty(self.bulk.location_id), 149)
        self.assertEqual(self._qty(loss), 1, 'transit shrinkage is booked as a loss')
        self.assertAlmostEqual(transfer.fp_dispatched_qty, 100)
        self.assertAlmostEqual(transfer.fp_received_qty, 99)
        self.assertAlmostEqual(transfer.fp_shrinkage_qty, 1)
        self.assertAlmostEqual(transfer.fp_shrinkage_percent, 1.0)
        self.assertTrue(transfer.fp_over_tolerance)
        self.assertTrue(transfer.fp_ncr_id)
        self.assertEqual(transfer.fp_ncr_id.severity, 'minor')
        self.assertAlmostEqual(self.bulk.pending_dispatch_qty, 149)

        # bulk centre -> plant carries its own collection and the received load
        onward = new_dispatch(self.env, self.bulk, self.product, 149)
        receive(onward, 149)
        self.assertEqual(onward.fp_arrival_picking_id.location_dest_id, plant)
        self.assertEqual(self._qty(self.bulk.location_id), 0)
        self.assertEqual(self._qty(self.transit), 0)
        self.assertEqual(self._qty(plant), 149)
        self.assertFalse(onward.fp_over_tolerance)
        self.assertFalse(onward.fp_ncr_id)
        self.assertAlmostEqual(onward.fp_average_rate, 40)

        pdf, _type = self.env['ir.actions.report']._render_qweb_pdf(
            'fp_procurement.action_report_collection_dispatch', onward.ids)
        self.assertTrue(pdf)

    def test_gain_in_transit(self):
        self._collect(self.village, self.village_farmer, 100)
        load = new_dispatch(self.env, self.village, self.product, 100)
        receive(load, 101)
        self.assertEqual(self._qty(self.transit), 0, 'a gain does not leave transit negative')
        self.assertEqual(self._qty(self.warehouse.lot_stock_id), 101)
        self.assertAlmostEqual(load.fp_shrinkage_qty, -1)
        self.assertFalse(load.fp_over_tolerance)

    def test_destination_checks(self):
        self._collect(self.village, self.village_farmer, 10)
        with self.assertRaises(ValidationError):
            new_dispatch(self.env, self.village, self.product, 10, dest_centre=self.village, validate=False)
        picking = new_dispatch(self.env, self.village, self.product, 10, dest_centre=self.bulk, validate=False)
        picking.fp_dest_centre_id = False
        picking.action_confirm()
        with self.assertRaises(UserError):
            picking.button_validate()

    def test_one_product_per_dispatch(self):
        other = self.env['product.product'].create({
            'name': 'Transfer Curd', 'type': 'consu', 'is_storable': True, 'purchase_ok': True,
            'fp_farmer_collectable': True,
        })
        picking = new_dispatch(self.env, self.village, self.product, 10, validate=False)
        picking.write({'move_ids': [(0, 0, {
            'product_id': other.id, 'product_uom_qty': 5, 'product_uom': other.uom_id.id,
            'location_id': picking.location_id.id, 'location_dest_id': picking.location_dest_id.id,
        })]})
        picking.action_confirm()
        with self.assertRaises(UserError):
            picking.button_validate()

    def test_only_collectable_products(self):
        other = self.env['product.product'].create({'name': 'Office Chair', 'purchase_ok': True})
        with self.assertRaises(ValidationError):
            self.env['fp.farmer.collection'].create({
                'collection_date': self.today, 'shift_id': self.shift.id, 'centre_id': self.village.id,
                'farmer_id': self.village_farmer.id, 'product_id': other.id, 'quantity': 1,
            })
        domain = self.env['fp.farmer.collection']._fields['product_id'].domain
        products = self.env['product.product'].search(literal_eval(domain))
        self.assertIn(self.product, products)
        self.assertNotIn(other, products)

    def test_collection_corrections_follow_stock(self):
        col = self._collect(self.village, self.village_farmer, 10)
        self.assertEqual(self._qty(self.village.location_id), 10)
        col.quantity = 12
        self.assertEqual(self._qty(self.village.location_id), 12)
        col.action_reset_draft()
        self.assertFalse(col.stock_booked)
        self.assertEqual(self._qty(self.village.location_id), 0)
        col.action_confirm()
        self.assertEqual(self._qty(self.village.location_id), 12)
        col.action_cancel()
        self.assertEqual(self._qty(self.village.location_id), 0)

    def test_lot_tracked_chain(self):
        product = self.env['product.product'].create({
            'name': 'Lot Milk', 'type': 'consu', 'is_storable': True, 'tracking': 'lot', 'purchase_ok': True,
            'fp_farmer_collectable': True, 'supplier_taxes_id': [(6, 0, [])],
        })
        product.standard_price = 40.0
        col = self._collect(self.village, self.village_farmer, 60, product=product)
        lot = self.env['stock.lot'].search([('product_id', '=', product.id)])
        self.assertEqual(lot.name, col._stock_lot_name())
        self.assertEqual(self._qty(self.village.location_id, product, lot), 60)
        transfer = new_dispatch(self.env, self.village, product, 60, dest_centre=self.bulk)
        self.assertEqual(transfer.fp_arrival_picking_id.move_line_ids.lot_id, lot,
                         'the arrival is reserved on the lot that left the centre')
        receive(transfer, 58)
        self.assertEqual(self._qty(self.bulk.location_id, product, lot), 58)
        self.assertEqual(self._qty(self.transit, product), 0)
        onward = new_dispatch(self.env, self.bulk, product, 58)
        receive(onward, 58)
        self.assertEqual(self._qty(self.warehouse.lot_stock_id, product, lot), 58,
                         'the farmer lot reaches the plant')
        self.assertEqual(self._qty(self.bulk.location_id, product), 0)
