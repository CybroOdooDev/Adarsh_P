# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

from odoo import Command, fields
from odoo.exceptions import UserError, ValidationError
from odoo.tests import tagged

from odoo.addons.fp_recipe.tests.common import FpRecipeCommon


@tagged('post_install', '-at_install')
class TestDisassembly(FpRecipeCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for xmlid in ('fp_safety.group_fp_safety_sanitation', 'fp_production.group_fp_weigh_dispense'):
            grp = cls.env.ref(xmlid, raise_if_not_found=False)
            if grp:
                cls.env.ref('base.group_user').sudo().implied_ids -= grp

        cls.operator = cls.env['res.users'].create({
            'name': 'Disassembly Op', 'login': 'fp_dis_op', 'email': 'dis_op@example.com',
            'group_ids': [(6, 0, [cls.env.ref('fp_base.group_fp_user').id])],
        })
        cls.fp_manager = cls.env['res.users'].create({
            'name': 'Disassembly Mgr', 'login': 'fp_dis_mgr', 'email': 'dis_mgr@example.com',
            'group_ids': [(6, 0, [cls.env.ref('fp_base.group_fp_manager').id])],
        })
        cls.plant = cls.env['stock.warehouse'].search([('company_id', '=', cls.env.company.id)], limit=1)
        cls.stock_loc = cls.plant.lot_stock_id

        cls.carcass = cls.env['product.product'].create({
            'name': 'Whole Beef Carcass', 'is_storable': True, 'tracking': 'lot',
            'uom_id': cls.kg_uom.id, 'fp_is_food': True, 'use_expiration_date': True,
        })
        cls.cut_ribeye = cls.env['product.product'].create({
            'name': 'Ribeye Cut', 'is_storable': True, 'tracking': 'lot',
            'uom_id': cls.kg_uom.id, 'fp_is_food': True,
            'use_expiration_date': True, 'expiration_time': 30,
        })
        cls.cut_sirloin = cls.env['product.product'].create({
            'name': 'Sirloin Cut', 'is_storable': True, 'tracking': 'lot',
            'uom_id': cls.kg_uom.id, 'fp_is_food': True,
            'use_expiration_date': True, 'expiration_time': 5,
        })
        cls.cut_trim = cls.env['product.product'].create({
            'name': 'Beef Trim', 'is_storable': True, 'tracking': 'lot',
            'uom_id': cls.kg_uom.id, 'fp_is_food': True,
        })
        cls.cut_waste = cls.env['product.product'].create({
            'name': 'Inedible Bone Waste', 'is_storable': True,
            'uom_id': cls.kg_uom.id,
        })

    def _make_input_lot(self, name, exp_days=10, qa_state='released', qty=200.0):
        lot = self.env['stock.lot'].create({
            'name': name, 'product_id': self.carcass.id, 'company_id': self.env.company.id,
            'fp_qa_state': qa_state,
            'expiration_date': fields.Datetime.now() + timedelta(days=exp_days) if exp_days is not None else False,
        })
        if qty:
            self.env['stock.quant']._update_available_quantity(self.carcass, self.stock_loc, qty, lot_id=lot)
        return lot

    def test_01_disassembly_weigh_lots_expiry_cap_and_stock(self):
        in_lot = self._make_input_lot('CARC-001', exp_days=10, qty=100.0)
        dis = self.env['fp.disassembly'].with_user(self.operator).create({
            'product_id': self.carcass.id,
            'lot_id': in_lot.id,
            'input_qty': 100.0,
            'loss_qty': 5.0,
            'line_ids': [
                Command.create({'product_id': self.cut_ribeye.id, 'output_type': 'main', 'tare_weight': 2.0, 'gross_weight': 42.0}),
                Command.create({'product_id': self.cut_sirloin.id, 'output_type': 'main', 'net_weight': 35.0}),
                Command.create({'product_id': self.cut_trim.id, 'output_type': 'byproduct', 'net_weight': 15.0}),
                Command.create({'product_id': self.cut_waste.id, 'output_type': 'waste', 'net_weight': 5.0}),
            ],
        })
        dis.action_start()
        dis.action_done()

        self.assertEqual(dis.state, 'done')
        self.assertEqual(dis.mb_state, 'balanced')
        self.assertAlmostEqual(dis.total_output_qty, 75.0, places=2)
        self.assertAlmostEqual(dis.total_byproduct_qty, 15.0, places=2)
        self.assertAlmostEqual(dis.total_waste_qty, 5.0, places=2)
        self.assertAlmostEqual(dis.gap_qty, 0.0, places=2)

        rib_line, sir_line, trim_line, _w = dis.line_ids.sorted('id')
        self.assertEqual(rib_line.lot_id.name, 'CARC-001-01')
        self.assertEqual(sir_line.lot_id.name, 'CARC-001-02')
        self.assertEqual(trim_line.lot_id.name, 'CARC-001-03')
        # Ribeye shelf life (30d) capped to input lot expiry (10d)
        self.assertAlmostEqual(rib_line.lot_id.expiration_date.timestamp(), in_lot.expiration_date.timestamp(), delta=5)
        # Sirloin shelf life (5d < 10d) keeps 5d
        expected_sir = dis.date_disassembly + timedelta(days=5)
        self.assertAlmostEqual(sir_line.lot_id.expiration_date.timestamp(), expected_sir.timestamp(), delta=5)

        # Stock quants updated: input consumed (0 left), outputs in stock
        self.assertAlmostEqual(self.env['stock.quant']._get_available_quantity(self.carcass, self.stock_loc, lot_id=in_lot), 0.0, places=2)
        self.assertAlmostEqual(self.env['stock.quant']._get_available_quantity(self.cut_ribeye, self.stock_loc, lot_id=rib_line.lot_id), 40.0, places=2)

    def test_02_held_or_expired_input_lot_refused_and_tare_check(self):
        held_lot = self._make_input_lot('CARC-HOLD', exp_days=10, qty=100.0)
        self.env['fp.hold'].create({
            'lot_id': held_lot.id,
            'reason_id': self.env.ref('fp_base.hold_reason_qc_failed').id,
        })
        dis = self.env['fp.disassembly'].with_user(self.operator).create({
            'product_id': self.carcass.id,
            'lot_id': held_lot.id,
            'input_qty': 100.0,
        })
        with self.assertRaisesRegex(UserError, 'on hold'):
            dis.action_start()

        with self.assertRaisesRegex(ValidationError, 'Gross weight must be greater than tare weight'):
            self.env['fp.disassembly.line'].create({
                'disassembly_id': dis.id, 'product_id': self.cut_ribeye.id,
                'tare_weight': 5.0, 'gross_weight': 4.0,
            })

    def test_03_mass_balance_gap_flagged_and_justified(self):
        in_lot = self._make_input_lot('CARC-GAP', exp_days=10, qty=100.0)
        dis = self.env['fp.disassembly'].with_user(self.operator).create({
            'product_id': self.carcass.id,
            'lot_id': in_lot.id,
            'input_qty': 100.0,
            'limit_pct': 2.0,
            'line_ids': [
                Command.create({'product_id': self.cut_ribeye.id, 'output_type': 'main', 'net_weight': 80.0}),
            ],
        })
        dis.action_done()
        self.assertEqual(dis.mb_state, 'flagged')
        self.assertAlmostEqual(dis.gap_pct, 20.0, places=2)

        with self.assertRaises(UserError):
            dis.with_user(self.operator).action_justify_gap()
        dis.with_user(self.fp_manager).write({'mb_reason': 'Trimming loss verified'})
        dis.with_user(self.fp_manager).action_justify_gap()
        self.assertEqual(dis.mb_state, 'justified')
        self.assertTrue(self.env['fp.override'].search([
            ('event', '=', 'mass_balance'), ('res_id', '=', dis.id),
        ]))

        # Second disassembly of the same input lot skips existing child lot suffix
        self.env['stock.quant']._update_available_quantity(self.carcass, self.stock_loc, 50.0, lot_id=in_lot)
        dis2 = self.env['fp.disassembly'].with_user(self.operator).create({
            'product_id': self.carcass.id,
            'lot_id': in_lot.id,
            'input_qty': 50.0,
            'line_ids': [
                Command.create({'product_id': self.cut_ribeye.id, 'output_type': 'main', 'net_weight': 50.0}),
            ],
        })
        dis2.action_done()
        self.assertEqual(dis2.line_ids[:1].lot_id.name, 'CARC-GAP-02')
