from odoo.exceptions import UserError
from odoo.tests.common import TransactionCase


class TestWmDisposalOrder(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.category = cls.env['wm.waste.category'].create({
            'name': 'Test Disposal Category',
            'code': 'TDC',
        })
        cls.product = cls.env['product.product'].create({
            'name': 'Test Disposal Material',
            'is_waste_material': True,
            'wm_waste_category_id': cls.category.id,
        })
        cls.facility = cls.env['wm.disposal.facility'].create({
            'name': 'Test Incineration Plant',
        })

    def _create_batch(self, qty=100.0):
        return self.env['waste.batch'].create({
            'category_id': self.category.id,
            'treatment_method': 'incineration',
            'line_ids': [(0, 0, {
                'product_id': self.product.id,
                'quantity': qty,
            })],
        })

    def test_01_disposal_order_lifecycle_and_guard_rails(self):
        batch = self._create_batch(qty=200.0)
        order = self.env['wm.disposal.order'].create({
            'waste_batch_id': batch.id,
            'treatment_method': 'incineration',
            'disposal_facility_id': self.facility.id,
            'destroyed_weight': 200.0,
        })
        self.assertEqual(order.input_qty, 200.0)
        self.assertFalse(order.weight_variance_warning)

        # Duplicate active disposal order on same batch must fail
        with self.assertRaises(UserError):
            self.env['wm.disposal.order'].create({
                'waste_batch_id': batch.id,
                'treatment_method': 'landfill',
                'disposal_facility_id': self.facility.id,
            })

        order.action_start()
        self.assertEqual(order.state, 'in_progress')
        order.action_done()
        self.assertEqual(order.state, 'done')
        self.assertTrue(order.destruction_date)
        self.assertEqual(batch.status, 'disposed')

    def test_02_weight_variance_warning(self):
        batch = self._create_batch(qty=100.0)
        order = self.env['wm.disposal.order'].create({
            'waste_batch_id': batch.id,
            'treatment_method': 'final_destruction',
            'disposal_facility_id': self.facility.id,
            'destroyed_weight': 80.0,
        })
        self.assertTrue(order.weight_variance_warning)

    def test_03_disposal_order_scraps_received_stock(self):
        stock_loc = self.env.ref('stock.stock_location_stock')
        batch = self.env['waste.batch'].create({
            'category_id': self.category.id,
            'treatment_method': 'incineration',
            'location_id': stock_loc.id,
            'is_received': True,
            'status': 'received',
            'line_ids': [(0, 0, {
                'product_id': self.product.id,
                'quantity': 50.0,
            })],
        })
        self.env['stock.quant']._update_available_quantity(self.product, stock_loc, 50.0)
        order = self.env['wm.disposal.order'].create({
            'waste_batch_id': batch.id,
            'treatment_method': 'incineration',
            'disposal_facility_id': self.facility.id,
            'destroyed_weight': 50.0,
        })
        order.action_done()
        self.assertEqual(batch.status, 'disposed')
        remaining_qty = self.env['stock.quant']._get_available_quantity(self.product, stock_loc)
        self.assertEqual(remaining_qty, 0.0)
