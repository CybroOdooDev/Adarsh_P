from odoo.exceptions import UserError
from odoo.tests import tagged
from odoo.tests.common import TransactionCase


@tagged('post_install', '-at_install')
class TestShrinkage(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        cls.warehouse = env['stock.warehouse'].search([('company_id', '=', env.company.id)], limit=1)
        cls.stock = cls.warehouse.lot_stock_id
        cls.reason = env.ref('fp_base.loss_spillage')
        cls.cheese = env['product.product'].create({
            'name': 'Shrink Cheese', 'is_storable': True, 'tracking': 'lot', 'standard_price': 5.0,
        })
        cls.lot = env['stock.lot'].create({'name': 'SHR-L1', 'product_id': cls.cheese.id, 'company_id': env.company.id})
        cls.lot.fp_qa_state = 'released'
        env['stock.quant']._update_available_quantity(cls.cheese, cls.stock, 100, lot_id=cls.lot)
        cls.grain = env['product.product'].create({'name': 'Shrink Grain', 'is_storable': True, 'standard_price': 2.0})
        cls.centre = env['fp.collection.centre'].create({
            'name': 'Shrink Centre', 'code': 'SC1', 'warehouse_id': cls.warehouse.id,
        })
        env['stock.quant']._update_available_quantity(cls.grain, cls.centre.location_id, 50)
        cls.user = env['res.users'].create({
            'name': 'Store Keeper', 'login': 'shrink_user',
            'group_ids': [(6, 0, [env.ref('fp_base.group_fp_user').id])],
        })

    def _shrink(self, **vals):
        values = {'place': 'plant', 'warehouse_id': self.warehouse.id, 'product_id': self.cheese.id,
                  'lot_id': self.lot.id, 'quantity': 12, 'reason_id': self.reason.id, 'cause': 'damage'}
        values.update(vals)
        return self.env['fp.shrinkage'].create(values)

    def _on_hand(self, product, location, lot=None):
        return self.env['stock.quant']._get_available_quantity(product, location, lot_id=lot, strict=False,
                                                                 allow_negative=True)

    def test_plant_shrinkage_takes_stock_out(self):
        rec = self._shrink()
        self.assertEqual(rec.location_id, self.stock)
        self.assertEqual(rec.available_qty, 100)
        self.assertAlmostEqual(rec.value, 60.0)
        rec.action_confirm()
        self.assertEqual(rec.state, 'done')
        self.assertEqual(rec.move_id.state, 'done')
        self.assertEqual(rec.move_id.location_dest_id.usage, 'inventory')
        self.assertEqual(rec.move_id.location_dest_id.company_id, self.env.company)
        self.assertEqual(rec.move_id.move_line_ids.lot_id, self.lot)
        self.assertAlmostEqual(self._on_hand(self.cheese, self.stock, self.lot), 88)
        self.assertAlmostEqual(rec.qty_before, 100)
        self.assertAlmostEqual(rec.shrinkage_pct, 12.0)
        with self.assertRaises(UserError):
            rec.unlink()
        with self.assertRaises(UserError):
            rec.action_cancel()

    def test_centre_shrinkage(self):
        rec = self._shrink(place='centre', centre_id=self.centre.id, product_id=self.grain.id, lot_id=False,
                           quantity=5, cause='moisture')
        self.assertEqual(rec.location_id, self.centre.location_id)
        rec.action_confirm()
        self.assertAlmostEqual(self._on_hand(self.grain, self.centre.location_id), 45)
        self.assertEqual(self.centre.shrinkage_count, 1)
        self.assertEqual(self.centre.action_view_shrinkage()['domain'], [('centre_id', '=', self.centre.id)])

    def test_checks(self):
        with self.assertRaises(UserError, msg='more than on hand'):
            self._shrink(quantity=150).action_confirm()
        with self.assertRaises(UserError, msg='lot required for a lot-tracked product'):
            self._shrink(lot_id=False).action_confirm()
        with self.assertRaises(Exception, msg='quantity must be positive'), self.env.cr.savepoint():
            self._shrink(quantity=0)
        self.assertAlmostEqual(self._on_hand(self.cheese, self.stock, self.lot), 100)

    def test_large_loss_needs_approval(self):
        self.env['ir.config_parameter'].sudo().set_param('fp_procurement.shrinkage_approval_value', '50.0')
        rec = self._shrink().with_user(self.user)  # 12 x 5 = 60, above 50
        self.assertTrue(rec.needs_approval)
        rec.action_confirm()
        self.assertEqual(rec.state, 'to_approve')
        self.assertAlmostEqual(self._on_hand(self.cheese, self.stock, self.lot), 100, msg='not taken out yet')
        with self.assertRaises(UserError):
            rec.action_approve()
        rec.with_user(self.env.user).action_approve()  # admin is a Food Processing Manager
        self.assertEqual(rec.state, 'done')
        self.assertEqual(rec.approved_by_id, self.env.user)
        self.assertAlmostEqual(self._on_hand(self.cheese, self.stock, self.lot), 88)
        small = self._shrink(quantity=2).with_user(self.user)
        small.action_confirm()
        self.assertEqual(small.state, 'done', 'below the limit: no approval needed')
