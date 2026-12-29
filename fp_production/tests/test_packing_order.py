# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

from odoo import Command, fields
from odoo.exceptions import UserError
from odoo.tests import Form, tagged

from odoo.addons.fp_recipe.tests.common import FpRecipeCommon


@tagged('post_install', '-at_install')
class TestPackingOrder(FpRecipeCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for xmlid in ('fp_safety.group_fp_safety_sanitation', 'fp_production.group_fp_weigh_dispense'):
            grp = cls.env.ref(xmlid, raise_if_not_found=False)
            if grp:
                cls.env.ref('base.group_user').sudo().implied_ids -= grp

        cls.operator = cls.env['res.users'].create({
            'name': 'Packing Op', 'login': 'fp_pack_op', 'email': 'pack_op@example.com',
            'group_ids': [(6, 0, [cls.env.ref('fp_base.group_fp_user').id])],
        })
        cls.fp_manager = cls.env['res.users'].create({
            'name': 'Packing Mgr', 'login': 'fp_pack_mgr', 'email': 'pack_mgr@example.com',
            'group_ids': [(6, 0, [cls.env.ref('fp_base.group_fp_manager').id])],
        })
        cls.plant = cls.env['stock.warehouse'].search([('company_id', '=', cls.env.company.id)], limit=1)
        cls.stock_loc = cls.plant.lot_stock_id
        cls.unit_uom = cls.env.ref('uom.product_uom_unit')

        cls.bulk_biscuit = cls.env['product.product'].create({
            'name': 'Bulk Chocolate Biscuits', 'is_storable': True, 'tracking': 'lot',
            'uom_id': cls.kg_uom.id, 'fp_is_food': True, 'use_expiration_date': True,
        })
        # Packed SKU: 0.5 kg per unit pouch, 30d shelf life
        cls.packed_pouch = cls.env['product.product'].create({
            'name': 'Chocolate Biscuits 500g Pouch', 'is_storable': True, 'tracking': 'lot',
            'uom_id': cls.unit_uom.id, 'weight': 0.5, 'fp_is_food': True,
            'use_expiration_date': True, 'expiration_time': 30,
        })
        cls.pouch_film = cls.env['product.product'].create({
            'name': 'Printed Pouch 500g', 'is_storable': True, 'uom_id': cls.unit_uom.id,
        })
        cls.pkg_type = cls.env['stock.package.type'].create({'name': 'Master Carton'})

    def _make_bulk_lot(self, name, exp_days=12, qty=100.0):
        lot = self.env['stock.lot'].create({
            'name': name, 'product_id': self.bulk_biscuit.id, 'company_id': self.env.company.id,
            'fp_qa_state': 'released',
            'expiration_date': fields.Datetime.now() + timedelta(days=exp_days),
        })
        if qty:
            self.env['stock.quant']._update_available_quantity(self.bulk_biscuit, self.stock_loc, qty, lot_id=lot)
        return lot

    def test_01_pack_bulk_lot_with_packaging_package_and_expiry_cap(self):
        bulk_lot = self._make_bulk_lot('BLK-2026-01', exp_days=12, qty=100.0)
        self.env['stock.quant']._update_available_quantity(self.pouch_film, self.stock_loc, 500.0)

        # Pack 50 kg bulk + 100 pouches -> 100 packed units (100 * 0.5 kg = 50 kg)
        pck = self.env['fp.packing.order'].with_user(self.operator).create({
            'bulk_product_id': self.bulk_biscuit.id,
            'bulk_lot_id': bulk_lot.id,
            'bulk_qty': 50.0,
            'packed_product_id': self.packed_pouch.id,
            'packed_qty': 100.0,
            'package_type_id': self.pkg_type.id,
            'packaging_line_ids': [
                Command.create({'product_id': self.pouch_film.id, 'qty': 100.0}),
            ],
        })
        pck.action_start()
        pck.action_done()

        self.assertEqual(pck.state, 'done')
        self.assertEqual(pck.mb_state, 'balanced')
        self.assertAlmostEqual(pck.packed_equiv_qty, 50.0, places=2)
        self.assertAlmostEqual(pck.gap_qty, 0.0, places=2)
        self.assertEqual(pck.packed_lot_id.name, 'BLK-2026-01-P01')
        self.assertEqual(pck.packed_lot_id.fp_bulk_lot_id, bulk_lot)
        self.assertIn(pck.packed_lot_id, bulk_lot.fp_packed_lot_ids)
        self.assertTrue(pck.package_id)
        self.assertEqual(pck.package_id.package_type_id, self.pkg_type)
        # Packed shelf life (30d) capped to bulk lot expiry (12d)
        self.assertAlmostEqual(pck.packed_lot_id.expiration_date.timestamp(), bulk_lot.expiration_date.timestamp(), delta=5)

        # Stock quants updated
        self.assertAlmostEqual(self.env['stock.quant']._get_available_quantity(self.bulk_biscuit, self.stock_loc, lot_id=bulk_lot), 50.0, places=2)
        self.assertAlmostEqual(self.env['stock.quant']._get_available_quantity(self.pouch_film, self.stock_loc), 400.0, places=2)
        self.assertAlmostEqual(self.env['stock.quant']._get_available_quantity(self.packed_pouch, self.stock_loc, lot_id=pck.packed_lot_id), 100.0, places=2)

        # Second packing from same bulk lot gets -P02, and packed_qty auto-calculates (50 kg / 0.5 kg = 100)
        pck2 = self.env['fp.packing.order'].with_user(self.operator).create({
            'bulk_product_id': self.bulk_biscuit.id,
            'bulk_lot_id': bulk_lot.id,
            'bulk_qty': 50.0,
            'packed_product_id': self.packed_pouch.id,
        })
        self.assertAlmostEqual(pck2.packed_qty, 100.0, places=2)
        pck2.action_done()
        self.assertEqual(pck2.packed_lot_id.name, 'BLK-2026-01-P02')

        # Verify Packing Order and Stock Lot form views open cleanly
        Form(pck)
        Form(pck.packed_lot_id.with_user(self.env.user))
        Form(bulk_lot.with_user(self.env.user))

    def test_02_held_bulk_lot_refused_and_gap_flagged(self):
        held_lot = self._make_bulk_lot('BLK-HOLD', exp_days=12, qty=50.0)
        self.env['fp.hold'].create({
            'lot_id': held_lot.id,
            'reason_id': self.env.ref('fp_base.hold_reason_qc_failed').id,
        })
        pck_hold = self.env['fp.packing.order'].with_user(self.operator).create({
            'bulk_product_id': self.bulk_biscuit.id,
            'bulk_lot_id': held_lot.id,
            'bulk_qty': 50.0,
            'packed_product_id': self.packed_pouch.id,
            'packed_qty': 100.0,
        })
        with self.assertRaisesRegex(UserError, 'on hold'):
            pck_hold.action_start()

        # Gap over limit flagged & justified
        ok_lot = self._make_bulk_lot('BLK-GAP', exp_days=12, qty=50.0)
        pck_gap = self.env['fp.packing.order'].with_user(self.operator).create({
            'bulk_product_id': self.bulk_biscuit.id,
            'bulk_lot_id': ok_lot.id,
            'bulk_qty': 50.0,
            'packed_product_id': self.packed_pouch.id,
            'packed_qty': 80.0,  # 40 kg vs 50 kg -> 20% gap
            'limit_pct': 2.0,
        })
        pck_gap.action_done()
        self.assertEqual(pck_gap.mb_state, 'flagged')
        with self.assertRaises(UserError):
            pck_gap.with_user(self.operator).action_justify_gap()
        pck_gap.with_user(self.fp_manager).write({'mb_reason': 'Verified hopper residue'})
        pck_gap.with_user(self.fp_manager).action_justify_gap()
        self.assertEqual(pck_gap.mb_state, 'justified')
