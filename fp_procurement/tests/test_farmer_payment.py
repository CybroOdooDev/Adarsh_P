import base64
from datetime import date

from odoo.exceptions import UserError
from odoo.tests import tagged
from odoo.tests.common import TransactionCase


@tagged('post_install', '-at_install')
class TestFarmerPayment(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        cls.today = date.today()
        cls.warehouse = env['stock.warehouse'].search([('company_id', '=', env.company.id)], limit=1)
        cls.shift = env.ref('fp_procurement.collection_shift_morning')
        cls.product = env['product.product'].create({
            'name': 'Test Paddy', 'type': 'consu', 'purchase_ok': True, 'fp_farmer_collectable': True, 'supplier_taxes_id': [(6, 0, [])],
        })
        cls.centre = env['fp.collection.centre'].create({
            'name': 'Pay Centre', 'code': 'PC1', 'warehouse_id': cls.warehouse.id,
        })
        Partner = env['res.partner']
        cls.bank_farmer = Partner.create({
            'name': 'Bank Farmer', 'is_farmer': True, 'collection_centre_id': cls.centre.id,
            'farmer_payment_mode': 'bank',
        })
        cls.bank_account = env['res.partner.bank'].create({
            'partner_id': cls.bank_farmer.id, 'acc_number': 'FARM-ACC-001', 'bank_name': 'Village Bank',
        })
        cls.cash_farmer = Partner.create({
            'name': 'Cash Farmer', 'is_farmer': True, 'collection_centre_id': cls.centre.id,
            'farmer_payment_mode': 'cash',
        })
        cls.mobile_farmer = Partner.create({
            'name': 'Mobile Farmer', 'is_farmer': True, 'collection_centre_id': cls.centre.id,
            'farmer_payment_mode': 'mobile',
        })
        (cls.bank_farmer | cls.cash_farmer | cls.mobile_farmer).action_farmer_activate()
        cls.product.standard_price = 40.0
        if not env['account.journal'].search([('type', '=', 'cash'), ('company_id', '=', env.company.id)], limit=1):
            env['account.journal'].create({'name': 'Centre Cash', 'code': 'TCSH', 'type': 'cash'})

    def _settle(self, quantities):
        """Collect ``{farmer: qty}`` at 40 per unit, settle, create and post the bills."""
        collections = self.env['fp.farmer.collection']
        for farmer, qty in quantities.items():
            collections |= collections.create({
                'collection_date': self.today, 'shift_id': self.shift.id, 'centre_id': self.centre.id,
                'farmer_id': farmer.id, 'product_id': self.product.id, 'quantity': qty,
            })
        collections.action_confirm()
        settlement = self.env['fp.farmer.settlement'].create({
            'date_from': self.today, 'date_to': self.today,
            'farmer_ids': [(6, 0, [farmer.id for farmer in quantities])],
        })
        settlement.action_compute()
        settlement.action_create_bills()
        settlement.action_post_bills()
        return settlement

    def _run_for(self, settlement):
        action = settlement.action_create_payment_run()
        return self.env['fp.farmer.payment.run'].browse(action['res_id'])

    def _line(self, run, farmer):
        return run.line_ids.filtered(lambda l: l.farmer_id == farmer)

    def test_payment_run_mixed_modes(self):
        settlement = self._settle({self.bank_farmer: 10, self.cash_farmer: 5})
        self.assertEqual(settlement.payment_status, 'not_paid')
        run = self._run_for(settlement)
        self.assertEqual(len(run.line_ids), 2)
        self.assertEqual(self._line(run, self.bank_farmer).bank_account_id, self.bank_account)
        self.assertEqual(self._line(run, self.cash_farmer).payment_mode, 'cash')
        self.assertAlmostEqual(run.amount_bank, 400)
        self.assertAlmostEqual(run.amount_cash, 200)

        run.action_approve()
        self.assertEqual(run.state, 'approved')
        action = run.action_export_files()
        self.assertEqual(action['tag'], 'display_notification')
        self.assertEqual(action['params']['next']['url'], f'/fp_procurement/payout_files/{run.id}')
        self.assertEqual(run.message_ids[:1].attachment_ids.mapped('name'), [run.bank_file_name])
        bank_csv = base64.b64decode(run.bank_file).decode()
        self.assertIn('FARM-ACC-001', bank_csv)
        self.assertIn('400.00', bank_csv)
        self.assertNotIn('Cash Farmer', bank_csv)
        self.assertFalse(run.mobile_file)

        run.action_register_payments()
        self.assertEqual(run.state, 'paid')
        self.assertEqual(len(run.payment_ids), 2)
        self.assertEqual(self._line(run, self.cash_farmer).payment_id.journal_id, run.cash_journal_id)
        for bill in settlement.bill_ids:
            self.assertIn(bill.payment_state, ('paid', 'in_payment'))
        self.assertEqual(settlement.payment_status, 'paid')
        self.assertAlmostEqual(settlement.amount_due, 0)
        self.assertFalse(self.bank_farmer.farmer_unpaid_bill_count)

    def test_dashboard_payments(self):
        Dashboard = self.env['fp.collection.dashboard']
        settlement = self._settle({self.bank_farmer: 10, self.cash_farmer: 5})
        payout = Dashboard.get_data('today', centre_id=self.centre.id)['hero']['payout']
        parts = {p['key']: p for p in payout['parts']}
        self.assertAlmostEqual(payout['value'], 600, msg='both bills due')
        self.assertEqual((parts['bank']['due'], parts['cash']['due']), (400, 200))
        self.assertEqual(payout['paid'], 0)

        run = self._run_for(settlement)
        run.action_approve()
        run.action_register_payments()
        # the tiles follow how a bill was paid, not the farmer's current preferred mode
        self.bank_farmer.farmer_payment_mode = 'mobile'
        data = Dashboard.get_data('today', centre_id=self.centre.id)
        payout = data['hero']['payout']
        parts = {p['key']: p for p in payout['parts']}
        self.assertEqual(payout['value'], 0, 'nothing due anymore')
        self.assertAlmostEqual(payout['paid'], 600)
        self.assertEqual((parts['bank']['amount'], parts['bank']['count']), (400, 1))
        self.assertEqual((parts['cash']['amount'], parts['cash']['count']), (200, 1))
        self.assertEqual(parts['mobile']['amount'], 0)
        self.assertAlmostEqual(payout['purchased'], data['hero']['amount']['value'])
        last = payout['last']
        self.assertIn(last['farmer'], ('Bank Farmer', 'Cash Farmer'))
        self.assertTrue(last['bills'])
        self.assertEqual(last['action']['res_model'], 'account.move')
        for part in payout['parts']:
            for key in ('action', 'due_action'):
                self.env[part[key]['res_model']].search(part[key]['domain'])

    def test_missing_wallet_blocks_approval_until_held(self):
        settlement = self._settle({self.bank_farmer: 10, self.mobile_farmer: 5})
        run = self._run_for(settlement)
        mobile_line = self._line(run, self.mobile_farmer)
        self.assertTrue(mobile_line.issue)
        with self.assertRaises(UserError):
            run.action_approve()
        mobile_line.write({'on_hold': True, 'hold_reason': 'Wallet number to be confirmed'})
        self.assertAlmostEqual(run.amount_total, 400)
        self.assertAlmostEqual(run.amount_on_hold, 200)
        run.action_approve()
        run.action_register_payments()
        self.assertFalse(mobile_line.payment_id)
        self.assertEqual(mobile_line.bill_id.payment_state, 'not_paid')
        self.assertEqual(settlement.payment_status, 'partial')
        self.assertAlmostEqual(self.mobile_farmer.farmer_unpaid_amount, 200)

    def test_partial_payment_and_next_run(self):
        settlement = self._settle({self.bank_farmer: 10})
        run = self._run_for(settlement)
        line = run.line_ids
        line.amount = 150
        run.action_approve()
        run.action_register_payments()
        self.assertEqual(line.bill_id.payment_state, 'partial')
        self.assertAlmostEqual(line.bill_id.amount_residual, 250)
        self.assertEqual(settlement.payment_status, 'partial')

        next_run = self._run_for(settlement)
        self.assertAlmostEqual(next_run.line_ids.amount, 250)

    def test_amount_above_due_is_an_issue(self):
        settlement = self._settle({self.bank_farmer: 10})
        run = self._run_for(settlement)
        run.line_ids.amount = 500
        self.assertTrue(run.line_ids.issue)
        with self.assertRaises(UserError):
            run.action_approve()

    def test_cancel_paid_run_reopens_bills(self):
        settlement = self._settle({self.cash_farmer: 5})
        run = self._run_for(settlement)
        run.action_approve()
        run.action_register_payments()
        payment = run.payment_ids
        self.assertEqual(settlement.payment_status, 'paid')
        run.action_cancel()
        self.assertEqual(run.state, 'cancelled')
        self.assertEqual(payment.state, 'canceled')
        self.assertEqual(settlement.bill_ids.payment_state, 'not_paid')
        self.assertEqual(settlement.payment_status, 'not_paid')
        # and the bill can be paid again in a new run
        self.assertEqual(len(self._run_for(settlement).line_ids), 1)

    def test_bill_in_one_open_run_only(self):
        settlement = self._settle({self.bank_farmer: 10})
        self._run_for(settlement)
        with self.assertRaises(UserError):
            self._run_for(settlement)

    def test_lines_locked_after_approval(self):
        settlement = self._settle({self.bank_farmer: 10})
        run = self._run_for(settlement)
        run.action_approve()
        with self.assertRaises(UserError):
            run.line_ids.amount = 100
        run.action_reset_draft()
        run.line_ids.amount = 100
        self.assertAlmostEqual(run.amount_total, 100)

    def test_draft_bills_cannot_be_paid(self):
        collection = self.env['fp.farmer.collection'].create({
            'collection_date': self.today, 'shift_id': self.shift.id, 'centre_id': self.centre.id,
            'farmer_id': self.cash_farmer.id, 'product_id': self.product.id, 'quantity': 3,
        })
        collection.action_confirm()
        settlement = self.env['fp.farmer.settlement'].create({
            'date_from': self.today, 'date_to': self.today, 'farmer_ids': [(6, 0, self.cash_farmer.ids)],
        })
        settlement.action_compute()
        settlement.action_create_bills()
        with self.assertRaises(UserError):
            settlement.action_create_payment_run()
