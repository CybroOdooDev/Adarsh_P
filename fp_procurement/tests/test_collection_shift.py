from ast import literal_eval
from datetime import date

from odoo.exceptions import UserError, ValidationError
from odoo.tests import tagged
from odoo.tests.common import TransactionCase


@tagged('post_install', '-at_install')
class TestCollectionShift(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        cls.today = date.today()
        cls.warehouse = env['stock.warehouse'].search([('company_id', '=', env.company.id)], limit=1)
        cls.morning = env.ref('fp_procurement.collection_shift_morning')
        cls.evening = env.ref('fp_procurement.collection_shift_evening')
        cls.product = env['product.product'].create({
            'name': 'Shift Test Milk', 'type': 'consu', 'purchase_ok': True, 'fp_farmer_collectable': True, 'supplier_taxes_id': [(6, 0, [])],
        })
        clerk_group = env.ref('fp_procurement.group_collection_clerk')
        cls.clerk = env['res.users'].create({
            'name': 'Shift Clerk', 'login': 'shift_clerk_test', 'group_ids': [(6, 0, clerk_group.ids)],
        })
        cls.other_clerk = env['res.users'].create({
            'name': 'Other Shift Clerk', 'login': 'shift_clerk_other_test', 'group_ids': [(6, 0, clerk_group.ids)],
        })
        cls.manager_user = env['res.users'].create({
            'name': 'Centre In-charge', 'login': 'shift_incharge_test', 'group_ids': [(6, 0, clerk_group.ids)],
        })
        cls.centre = env['fp.collection.centre'].create({
            'name': 'Shift Centre', 'code': 'SC1', 'warehouse_id': cls.warehouse.id,
            'user_ids': [(6, 0, cls.clerk.ids)], 'manager_id': cls.manager_user.id,
        })
        Partner = env['res.partner']
        cls.farmers = Partner.create([
            {'name': f'Shift Farmer {i}', 'is_farmer': True, 'collection_centre_id': cls.centre.id}
            for i in range(1, 4)
        ])
        cls.farmers.action_farmer_activate()
        cls.farmers.vendor_approved = True  # as set by an approved vendor approval
        cls.f1, cls.f2, cls.f3 = cls.farmers
        # shift-based collection on; the product pays 40 (Cost), 39 in the evening
        cls.shift_group = env.ref('fp_procurement.group_fp_collection_shift')
        cls._set_shifts(True)
        cls.product.write({
            'standard_price': 40.0, 'fp_shift_pricing': True,
            'fp_shift_price_ids': [(0, 0, {'shift_id': cls.evening.id, 'price': 39.0})],
        })

    @classmethod
    def _set_shifts(cls, enabled):
        cls.env.ref('base.group_user').write({'implied_ids': [(4 if enabled else 3, cls.shift_group.id)]})

    def _sheet(self, shift=None, user=None):
        Sheet = self.env['fp.collection.shift.sheet']
        if user:
            Sheet = Sheet.with_user(user)
        return Sheet.create({
            'centre_id': self.centre.id, 'collection_date': self.today,
            'shift_id': (shift or self.morning).id, 'product_id': self.product.id,
        })

    def _row(self, farmer, qty):
        return (0, 0, {'farmer_id': farmer.id, 'quantity': qty})

    # ------------------------------------------------------------------ shift-wise prices
    def test_shift_price(self):
        Product = self.product
        self.assertAlmostEqual(Product._fp_collection_price(self.evening), 39.0)
        self.assertAlmostEqual(Product._fp_collection_price(self.morning), 40.0, msg='no morning line: Cost')
        evening = self._sheet(self.evening)
        evening.write({'collection_ids': [self._row(self.f1, 10)]})
        self.assertAlmostEqual(evening.collection_ids.rate, 39.0)
        morning = self._sheet(self.morning)
        morning.write({'collection_ids': [self._row(self.f1, 10)]})
        self.assertAlmostEqual(morning.collection_ids.rate, 40.0)

    def test_shift_pricing_off_uses_cost(self):
        self.product.fp_shift_pricing = False
        self.assertAlmostEqual(self.product._fp_collection_price(self.evening), 40.0)

    def test_shift_price_history_and_unique(self):
        line = self.product.fp_shift_price_ids
        line.price = 38.5
        self.assertIn('39.0', self.product.product_tmpl_id.message_ids[:1].body)
        self.assertIn('38.5', self.product.product_tmpl_id.message_ids[:1].body)
        with self.assertRaises(Exception), self.cr.savepoint():
            self.env['fp.product.shift.price'].create({
                'product_tmpl_id': self.product.product_tmpl_id.id, 'shift_id': self.evening.id, 'price': 1.0,
            })

    def test_setting_off(self):
        self._set_shifts(False)
        self.assertFalse(self.env['fp.collection.shift']._shift_collection_enabled())
        # no shift needed, the shift prices are ignored, and shift sheets are not available
        self.assertAlmostEqual(self.product._fp_collection_price(self.evening), 40.0)
        col = self.env['fp.farmer.collection'].create({
            'collection_date': self.today, 'centre_id': self.centre.id, 'farmer_id': self.f1.id,
            'product_id': self.product.id, 'quantity': 5,
        })
        self.assertFalse(col.shift_id)
        col.action_confirm()
        self.assertEqual(col.state, 'confirmed')
        self.assertEqual(col._stock_lot_name(), 'SC1/%s' % self.today.strftime('%Y%m%d'))
        with self.assertRaises(UserError):
            self._sheet()
        self.assertFalse(self.env['fp.collection.dashboard'].get_data('today')['can_create_sheet'])
        self._set_shifts(True)
        col2 = self.env['fp.farmer.collection'].create({
            'collection_date': self.today, 'centre_id': self.centre.id, 'farmer_id': self.f2.id,
            'product_id': self.product.id, 'quantity': 5, 'shift_id': False,
        })
        with self.assertRaises(UserError):
            col2.action_confirm()   # the shift is required again

    # ------------------------------------------------------------------ shift sheet
    def test_sheet_grid_and_close(self):
        sheet = self._sheet(user=self.clerk).with_env(self.env)
        sheet.with_user(self.clerk).write({'collection_ids': [
            self._row(self.f1, 10),   # 400
            self._row(self.f2, 30),   # 1200
            self._row(self.f3, 5),    # rejected at the centre
        ]})
        rows = sheet.collection_ids
        row1 = rows.filtered(lambda c: c.farmer_id == self.f1)
        self.assertEqual(row1.shift_id, self.morning)
        self.assertEqual(row1.centre_id, self.centre)
        self.assertAlmostEqual(row1.rate, 40.0)
        self.assertEqual(sheet.absent_farmer_count, 0)
        row3 = rows.filtered(lambda c: c.farmer_id == self.f3)
        row3.note = 'Foreign matter'
        row3.with_user(self.clerk).action_reject()

        sheet.with_user(self.clerk).action_close()
        self.assertEqual(sheet.state, 'closed')
        self.assertEqual(sorted(rows.mapped('state')), ['confirmed', 'confirmed', 'rejected'])
        self.assertAlmostEqual(sheet.total_qty, 40)
        self.assertEqual(sheet.rejected_count, 1)
        self.assertAlmostEqual(sheet.rejected_qty, 5)
        self.assertAlmostEqual(sheet.total_amount, 1600)
        self.assertAlmostEqual(sheet.avg_rate, 40.0)
        self.assertEqual(sheet.closed_by_id, self.clerk)

        with self.assertRaises(UserError):
            sheet.write({'collection_ids': [self._row(self.f1, 3)]})

        # reopening is for supervisors
        with self.assertRaises(UserError):
            sheet.with_user(self.clerk).action_reopen()
        sheet.action_reopen()
        self.assertEqual(sheet.state, 'open')

        pdf, _type = self.env['ir.actions.report']._render_qweb_pdf(
            'fp_procurement.action_report_shift_register', sheet.ids)
        self.assertTrue(pdf)

    def test_no_price_blocks_close(self):
        self.product.write({'standard_price': 0.0, 'fp_shift_pricing': False})
        sheet = self._sheet()
        sheet.write({'collection_ids': [self._row(self.f1, 10)]})
        with self.assertRaises(UserError):
            sheet.action_close()
        self.assertEqual(sheet.state, 'open')

    def test_variance_needs_reason(self):
        sheet = self._sheet()
        sheet.write({'collection_ids': [self._row(self.f1, 100)], 'measured_qty': 95})
        self.assertAlmostEqual(sheet.variance_qty, -5)
        self.assertTrue(sheet.over_tolerance)
        with self.assertRaises(UserError):
            sheet.action_close()
        sheet.variance_reason = 'Spill while pouring into the tank'
        sheet.action_close()
        self.assertEqual(sheet.state, 'closed')
        self.assertTrue(sheet.activity_ids.filtered(lambda a: a.user_id == self.manager_user))

    def test_one_sheet_per_shift(self):
        self._sheet()
        with self.assertRaises(ValidationError):
            self._sheet()
        self._sheet(self.evening)

    def test_row_follows_sheet(self):
        sheet = self._sheet()
        sheet.write({'collection_ids': [self._row(self.f1, 10)]})
        with self.assertRaises(UserError):
            sheet.collection_ids.shift_id = self.evening
        with self.assertRaises(UserError):
            sheet.shift_id = self.evening

    def test_absent_farmers(self):
        sheet = self._sheet()
        sheet.write({'collection_ids': [self._row(self.f1, 10)]})
        self.assertEqual(sheet.absent_farmer_count, 2)
        action = sheet.action_view_absent_farmers()
        self.assertEqual(set(action['domain'][0][2]), set((self.f2 | self.f3).ids))

    def test_only_approved_farmers(self):
        """Farmers without an approved vendor approval are not offered, nor counted as not delivered."""
        self.f3.vendor_approved = False
        domain = self.env['fp.farmer.collection']._fields['farmer_id'].domain
        offered = self.env['res.partner'].search(literal_eval(domain))
        self.assertIn(self.f1, offered)
        self.assertNotIn(self.f3, offered)
        sheet = self._sheet()
        sheet.write({'collection_ids': [self._row(self.f1, 10)]})
        self.assertEqual(sheet.absent_farmer_count, 1)

    def test_clerk_of_other_centre(self):
        # both AccessError and the refusals of the module are user errors
        with self.assertRaises(UserError):
            self._sheet(user=self.other_clerk)
