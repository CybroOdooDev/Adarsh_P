from odoo.exceptions import UserError
from odoo.tests.common import TransactionCase


class TestIntakeGrading(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.partner = cls.env['res.partner'].create({'name': 'Raw Milk Vendor'})
        cls.product = cls.env['product.product'].create({
            'name': 'Raw Milk',
            'type': 'consu',
            'is_storable': True,
        })
        cls.chart = cls.env['intake.rate.chart'].create({
            'name': 'Raw Milk Quality Chart',
            'product_id': cls.product.id,
            'line_ids': [
                (0, 0, {
                    'parameter_name': 'Moisture',
                    'min_value': 0.0,
                    'max_value': 12.0,
                    'adjustment_type': 'fixed',
                    'adjustment_value': 0.5,
                }),
                (0, 0, {
                    'parameter_name': 'Moisture',
                    'min_value': 12.1,
                    'max_value': 16.0,
                    'adjustment_type': 'percentage',
                    'adjustment_value': -10.0,
                }),
                (0, 0, {
                    'parameter_name': 'Moisture',
                    'min_value': 16.1,
                    'max_value': 100.0,
                    'is_reject_range': True,
                }),
            ],
        })
        cls.po = cls.env['purchase.order'].create({
            'partner_id': cls.partner.id,
            'order_line': [(0, 0, {
                'product_id': cls.product.id,
                'product_qty': 100.0,
                'price_unit': 10.0,
            })],
        })
        cls.po.button_confirm()
        cls.picking = cls.po.picking_ids[:1]

    def test_01_grading_price_adjustment_and_receipt_gate(self):
        # Receipt validation is blocked until an approved grading exists
        with self.assertRaises(UserError):
            self.picking.button_validate()

        grading = self.env['intake.grading'].create({
            'picking_id': self.picking.id,
            'purchase_id': self.po.id,
            'partner_id': self.partner.id,
            'product_id': self.product.id,
            'rate_chart_id': self.chart.id,
            'base_price': 10.0,
            'line_ids': [(0, 0, {
                'parameter_name': 'Moisture',
                'measured_value': 14.0,
            })],
        })
        grading.action_grade()
        self.assertEqual(grading.state, 'graded')
        self.assertEqual(grading.total_adjustment, -1.0)
        self.assertEqual(grading.final_price, 9.0)

        grading.action_approve()
        self.assertEqual(grading.state, 'approved')
        self.assertEqual(self.po.order_line[:1].price_unit, 9.0)

        # Now receipt validation succeeds
        self.picking.button_validate()
        self.assertEqual(self.picking.state, 'done')

    def test_02_grading_reject_range_blocks_approval_and_creates_ncr(self):
        grading = self.env['intake.grading'].create({
            'picking_id': self.picking.id,
            'purchase_id': self.po.id,
            'partner_id': self.partner.id,
            'product_id': self.product.id,
            'rate_chart_id': self.chart.id,
            'base_price': 10.0,
            'line_ids': [(0, 0, {
                'parameter_name': 'Moisture',
                'measured_value': 18.0,
            })],
        })
        grading.action_grade()
        self.assertTrue(grading.has_rejection)
        with self.assertRaises(UserError):
            grading.action_approve()

        ncr_before = self.env['arrival.ncr'].search_count([])
        grading.action_reject()
        self.assertEqual(grading.state, 'rejected')
        self.assertEqual(self.env['arrival.ncr'].search_count([]), ncr_before + 1)
