from datetime import date, timedelta

from lxml import etree

from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged
from odoo.tests import Form
from odoo.tests.common import TransactionCase

from .collection_transfer_common import new_dispatch, receive


@tagged('post_install', '-at_install')
class TestFarmerCollection(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        cls.today = date.today()
        cls.warehouse = env['stock.warehouse'].search([('company_id', '=', env.company.id)], limit=1)
        cls.morning = env.ref('fp_procurement.collection_shift_morning')
        cls.product = env['product.product'].create({
            'name': 'Test Raw Milk', 'type': 'consu', 'is_storable': True, 'purchase_ok': True, 'fp_farmer_collectable': True,
            'supplier_taxes_id': [(6, 0, [])],
        })
        cls.clerk = env['res.users'].create({
            'name': 'Clerk', 'login': 'fc_clerk_test',
            'group_ids': [(6, 0, [env.ref('fp_procurement.group_collection_clerk').id])],
        })
        cls.other_clerk = env['res.users'].create({
            'name': 'Other Clerk', 'login': 'fc_clerk_other_test',
            'group_ids': [(6, 0, [env.ref('fp_procurement.group_collection_clerk').id])],
        })
        cls.centre = env['fp.collection.centre'].create({
            'name': 'Test Centre', 'code': 'TC1', 'warehouse_id': cls.warehouse.id,
            'user_ids': [(6, 0, cls.clerk.ids)],
        })
        cls.farmer = env['res.partner'].create({
            'name': 'Test Farmer', 'is_farmer': True, 'collection_centre_id': cls.centre.id,
        })
        cls.farmer.action_farmer_activate()
        cls.product.standard_price = 40.0
        cls.advance_type = env.ref('fp_procurement.deduction_type_advance')

    def _collect(self, qty, user=None, farmer=None, day=None):
        Collection = self.env['fp.farmer.collection']
        if user:
            Collection = Collection.with_user(user)
        return Collection.create({
            'collection_date': day or self.today,
            'shift_id': self.morning.id,
            'centre_id': self.centre.id,
            'farmer_id': (farmer or self.farmer).id,
            'product_id': self.product.id,
            'quantity': qty,
        })

    def test_farmer_code_and_ref(self):
        self.assertTrue(self.farmer.farmer_code)
        self.assertEqual(self.farmer.ref, self.farmer.farmer_code)
        self.assertEqual(self.farmer.farmer_state, 'active')

    def test_rate_from_product_cost(self):
        col = self._collect(10)
        self.assertAlmostEqual(col.rate, 40.0)
        col.action_confirm()
        self.assertEqual(col.state, 'confirmed')
        self.assertAlmostEqual(col.amount, 400.0)
        # a later price change does not reprice a confirmed delivery, and is logged on the product
        self.product.standard_price = 42.0
        self.assertAlmostEqual(col.rate, 40.0)
        self.assertIn('40.0 → 42.0', self.product.product_tmpl_id.message_ids[:1].body)
        self.assertAlmostEqual(self._collect(1).rate, 42.0)

    def test_manual_reject(self):
        col = self._collect(10)
        col.note = 'Sour smell'
        col.action_reject()
        self.assertEqual(col.state, 'rejected')
        self.assertEqual(col.amount, 0.0)
        self.assertEqual(col.reject_reason, 'Sour smell')
        self.assertFalse(col.stock_booked)

    def test_no_price_blocks_confirm(self):
        self.product.standard_price = 0.0
        col = self._collect(10)
        self.assertEqual(col.rate, 0.0)
        with self.assertRaises(UserError):
            col.action_confirm()

    def test_inactive_farmer_blocked(self):
        col = self._collect(10)
        self.farmer.action_farmer_suspend()
        with self.assertRaises(UserError):
            col.action_confirm()

    def test_clerk_sees_only_own_centre(self):
        col = self._collect(10, user=self.clerk)
        col.with_user(self.clerk).action_confirm()
        self.assertEqual(col.state, 'confirmed')
        with self.assertRaises(AccessError):
            col.with_user(self.other_clerk).read(['quantity'])

    def test_dispatch_receive_and_shrinkage(self):
        col1 = self._collect(100)
        col2 = self._collect(100)
        (col1 | col2).action_confirm()
        load = new_dispatch(self.env, self.centre, self.product, 200, fp_vehicle_number='KA01AB1234')
        self.assertEqual(load.fp_load_state, 'dispatched')
        self.assertAlmostEqual(load.fp_dispatched_qty, 200)
        arrival = load.fp_arrival_picking_id
        self.assertEqual(arrival.fp_vehicle_number, 'KA01AB1234')
        self.assertEqual(arrival.location_dest_id, self.warehouse.lot_stock_id)

        # the plant gate entry: its rules apply to the arrival, its net weight is the received quantity
        entry = self.env['gate.entry'].create({'vehicle_number': 'KA01AB1234', 'driver_name': 'Driver',
                                               'partner_id': self.env.company.partner_id.id,
                                               'inspection_skipped': True})
        arrival.fp_gate_entry_id = entry
        self.assertEqual(entry.picking_id, arrival)
        arrival.move_ids.quantity = 196
        with self.assertRaises(UserError):
            arrival.button_validate()   # no validated weighbridge ticket yet
        ticket = self.env['weighbridge.ticket'].create({'gate_entry_id': entry.id, 'gross_weight': 1196.0})
        ticket.tare_weight = 1000.0
        ticket.action_record_weight()
        ticket.action_validate()
        with Form(arrival) as form:
            form.fp_gate_entry_id = self.env['gate.entry']
            form.fp_gate_entry_id = entry
        self.assertAlmostEqual(arrival.move_ids.quantity, 196, msg='received quantity from the net weight')

        receive(load, 196)  # 2 % shrinkage, tolerance 0.5 %
        self.assertEqual(load.fp_load_state, 'received')
        self.assertAlmostEqual(load.fp_shrinkage_qty, 4)
        self.assertAlmostEqual(load.fp_shrinkage_percent, 2.0)
        self.assertTrue(load.fp_over_tolerance)
        self.assertTrue(load.fp_ncr_id)
        self.assertEqual(load.fp_ncr_id.severity, 'major')
        self.assertEqual(arrival.state, 'done')
        self.assertAlmostEqual(sum(arrival.move_ids.mapped('quantity')), 196)

    def test_dispatch_within_tolerance(self):
        col = self._collect(1000)
        col.action_confirm()
        load = new_dispatch(self.env, self.centre, self.product, 1000)
        receive(load, 998)
        self.assertFalse(load.fp_over_tolerance)
        self.assertFalse(load.fp_ncr_id)

    def test_settlement_bill_with_deductions(self):
        col1 = self._collect(10)   # 40 -> 400
        col2 = self._collect(20)   # 40 -> 800
        (col1 | col2).action_confirm()
        deduction = self.env['fp.farmer.deduction'].create({
            'farmer_id': self.farmer.id, 'type_id': self.advance_type.id,
            'amount': 1000, 'instalment_amount': 300,
        })
        deduction.action_approve()
        settlement = self.env['fp.farmer.settlement'].create({
            'date_from': self.today - timedelta(days=1), 'date_to': self.today,
            'farmer_ids': [(6, 0, self.farmer.ids)],
        })
        settlement.action_compute()
        self.assertEqual(settlement.state, 'computed')
        self.assertAlmostEqual(settlement.gross_amount, 1200)
        self.assertAlmostEqual(settlement.deduction_amount, 300)
        self.assertAlmostEqual(settlement.net_amount, 900)
        settlement.action_create_bills()
        self.assertEqual(settlement.state, 'billed')
        bill = settlement.bill_ids
        self.assertEqual(len(bill), 1)
        self.assertEqual(bill.move_type, 'in_invoice')
        self.assertAlmostEqual(bill.amount_total, 900)
        self.assertEqual(set((col1 | col2).mapped('state')), {'settled'})
        self.assertAlmostEqual(deduction.balance, 700)
        self.assertEqual(deduction.state, 'approved')

        # cancelling while bills are draft gives everything back
        settlement.action_cancel()
        self.assertEqual(settlement.state, 'cancelled')
        self.assertFalse(bill.exists())
        self.assertEqual(set((col1 | col2).mapped('state')), {'confirmed'})
        self.assertFalse((col1 | col2).settlement_id)
        self.assertAlmostEqual(deduction.balance, 1000)

    def test_deduction_capped_at_earnings(self):
        col = self._collect(5)  # 200
        col.action_confirm()
        deduction = self.env['fp.farmer.deduction'].create({
            'farmer_id': self.farmer.id, 'type_id': self.advance_type.id, 'amount': 1000,
        })
        deduction.action_approve()
        settlement = self.env['fp.farmer.settlement'].create({
            'date_from': self.today, 'date_to': self.today, 'farmer_ids': [(6, 0, self.farmer.ids)],
        })
        settlement.action_compute()
        self.assertAlmostEqual(settlement.deduction_amount, 200)
        self.assertAlmostEqual(settlement.net_amount, 0)

    def test_farmer_collection_setting(self):
        """Switched off in the settings, everything about farmers is hidden; open records refuse it."""
        company = self.env.company
        env = self.env
        env.user.group_ids |= env.ref('fp_procurement.group_collection_manager')
        root = env.ref('fp_procurement.menu_fp_farmer_collection')
        menus = root | env.ref('fp_procurement.menu_fp_fc_sec_reporting') | env.ref('fp_procurement.menu_fp_farmers')
        types = env['stock.picking.type'].with_context(active_test=False).search([
            ('company_id', '=', company.id), ('fp_collection_role', 'in', ('dispatch', 'arrival'))])

        def hidden(model, view_type, xpath):
            arch = etree.fromstring(env[model].get_view(view_type=view_type)['arch'])
            nodes = arch.xpath(xpath)
            return all('1' in (n.get('invisible'), n.get('column_invisible')) for n in nodes) if nodes else None

        def state():
            shown = env['ir.ui.menu'].load_web_menus(False)
            codes = {t['code'] for t in env['fp.kpi'].get_tiles()}
            return (
                [m.id in shown for m in menus], 'settlement_to_bill' in codes, set(types.mapped('active')),
                hidden('product.template', 'form', "//span[@name='farmer_collectable_option']"),
                hidden('product.product', 'search', "//filter[@name='filter_farmer_collectable']"),
                hidden('res.partner', 'form', "//page[@name='farmer'] | //field[@name='is_farmer'][not(ancestor::page)]"),
                hidden('fp.shrinkage', 'form', "//field[@name='place']"),
                hidden('stock.picking', 'list', "//field[@name='fp_load_state']"),
            )

        self.assertTrue(types)
        on = ([True] * 3, True, {True}, False, False, False, False, False)
        self.assertEqual(state(), on)

        collection = self._collect(10)
        with self.assertRaisesRegex(UserError, collection.name):
            env['res.config.settings'].create({'fp_farmer_collection_enabled': False}).execute()
        collection.unlink()
        env['res.config.settings'].create({'fp_farmer_collection_enabled': False}).execute()
        self.assertFalse(company.fp_farmer_collection_enabled)
        self.assertEqual(state(), ([False] * 3, False, {False}, True, True, True, True, True))
        with self.assertRaisesRegex(UserError, 'Switch on Farmer collection'):
            self._collect(10)

        # an ordinary contact, product and loss can still be made
        with Form(env['res.partner']) as form:
            form.name = 'Vendor'
        with Form(env['product.template']) as form:
            form.name = 'Salt'
        self.assertEqual(Form(env['fp.shrinkage']).place, 'plant')

        company.fp_farmer_collection_enabled = True
        self.assertEqual(state(), on)
        self.assertTrue(self._collect(10))
