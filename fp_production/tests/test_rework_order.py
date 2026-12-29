# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

from odoo import Command, fields
from odoo.exceptions import UserError
from odoo.tests import Form, tagged

from odoo.addons.fp_recipe.tests.common import FpRecipeCommon


@tagged('post_install', '-at_install')
class TestReworkOrder(FpRecipeCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for xmlid in ('fp_safety.group_fp_safety_sanitation', 'fp_production.group_fp_weigh_dispense'):
            grp = cls.env.ref(xmlid, raise_if_not_found=False)
            if grp:
                cls.env.ref('base.group_user').sudo().implied_ids -= grp

        cls.operator = cls.env['res.users'].create({
            'name': 'Rework Op', 'login': 'fp_rwk_op', 'email': 'rwk_op@example.com',
            'group_ids': [(6, 0, [cls.env.ref('fp_base.group_fp_user').id])],
        })
        cls.fp_manager = cls.env['res.users'].create({
            'name': 'Rework Mgr', 'login': 'fp_rwk_mgr', 'email': 'rwk_mgr@example.com',
            'group_ids': [(6, 0, [cls.env.ref('fp_base.group_fp_manager').id])],
        })
        cls.plant = cls.env['stock.warehouse'].search([('company_id', '=', cls.env.company.id)], limit=1)
        cls.stock_loc = cls.plant.lot_stock_id

        cls.allergen_gluten = cls.env.ref('fp_base.allergen_gluten')
        cls.allergen_milk = cls.env.ref('fp_base.allergen_milk')
        cls.allergen_soy = cls.env.ref('fp_base.allergen_soy')

        # Source product: Chocolate Biscuits (Gluten + Milk)
        cls.biscuit_prod = cls.env['product.product'].create({
            'name': 'Reworkable Biscuits', 'is_storable': True, 'tracking': 'lot',
            'uom_id': cls.kg_uom.id, 'fp_is_food': True,
            'use_expiration_date': True, 'expiration_time': 30,
            'fp_allergen_ids': [(6, 0, [cls.allergen_gluten.id, cls.allergen_milk.id])],
        })
        # Fresh syrup ingredient (Soy)
        cls.syrup_prod = cls.env['product.product'].create({
            'name': 'Binding Syrup', 'is_storable': True, 'tracking': 'lot',
            'uom_id': cls.kg_uom.id, 'fp_is_food': True,
            'fp_allergen_ids': [(6, 0, [cls.allergen_soy.id])],
        })
        # Plain biscuit product (only Gluten declared - triggers allergen mismatch if Milk source is reworked into it)
        cls.plain_biscuit = cls.env['product.product'].create({
            'name': 'Plain Biscuits', 'is_storable': True, 'tracking': 'lot',
            'uom_id': cls.kg_uom.id, 'fp_is_food': True,
            'use_expiration_date': True, 'expiration_time': 30,
            'fp_allergen_ids': [(6, 0, [cls.allergen_gluten.id])],
        })

    def _make_lot(self, product, name, qa_state='rejected', exp_days=15, qty=50.0):
        lot = self.env['stock.lot'].sudo().with_context(fp_reason='Test setup').create({
            'name': name, 'product_id': product.id, 'company_id': self.env.company.id,
            'fp_qa_state': qa_state,
            'expiration_date': fields.Datetime.now() + timedelta(days=exp_days),
        })
        if qty:
            self.env['stock.quant']._update_available_quantity(product, self.stock_loc, qty, lot_id=lot)
        return lot

    def test_01_rework_rejected_lot_keeps_source_allergens_and_quarantines(self):
        src_lot = self._make_lot(self.biscuit_prod, 'REJ-2026-01', qa_state='rejected', exp_days=10, qty=50.0)
        syrup_lot = self._make_lot(self.syrup_prod, 'SYR-2026-01', qa_state='released', exp_days=60, qty=20.0)

        rwk = self.env['fp.rework.order'].with_user(self.operator).create({
            'source_product_id': self.biscuit_prod.id,
            'source_lot_id': src_lot.id,
            'source_qty': 40.0,
            'output_product_id': self.biscuit_prod.id,
            'max_rework_pct': 100.0,
            'rework_type': 'reblend',
            'rework_reason': 'Broken biscuits re-blended with syrup',
            'added_line_ids': [
                Command.create({'product_id': self.syrup_prod.id, 'lot_id': syrup_lot.id, 'qty': 5.0}),
            ],
        })
        self.assertAlmostEqual(rwk.output_qty, 45.0, places=2)
        rwk.action_start()
        # Added syrup introduces Soy not declared on biscuit_prod -> blocked until manager overrides
        self.assertTrue(rwk.allergen_mismatch)
        self.assertIn(self.allergen_soy, rwk.undeclared_allergen_ids)
        with self.assertRaisesRegex(UserError, 'Allergen mismatch'):
            rwk.with_user(self.operator).action_done()

        rwk.with_user(self.fp_manager).write({'allergen_override_reason': 'Label updated for Soy'})
        rwk.with_user(self.fp_manager).action_approve_allergen_override()
        rwk.with_user(self.operator).action_done()

        self.assertEqual(rwk.state, 'done')
        self.assertEqual(rwk.mb_state, 'balanced')
        self.assertAlmostEqual(rwk.gap_qty, 0.0, places=2)
        out_lot = rwk.output_lot_id
        self.assertEqual(out_lot.name, 'REJ-2026-01-RWK01')
        self.assertEqual(out_lot.fp_rework_source_lot_id, src_lot)
        self.assertIn(out_lot, src_lot.fp_rework_child_lot_ids)
        self.assertEqual(out_lot.fp_status, 'quarantine')
        # Output lot keeps Gluten + Milk from source AND Soy from added syrup
        self.assertEqual(out_lot.fp_allergen_ids, self.allergen_gluten | self.allergen_milk | self.allergen_soy)
        # Expiry (30d) capped to source lot's remaining expiry (10d)
        self.assertAlmostEqual(out_lot.expiration_date.timestamp(), src_lot.expiration_date.timestamp(), delta=5)

        # Stock quants updated
        self.assertAlmostEqual(self.env['stock.quant']._get_available_quantity(self.biscuit_prod, self.stock_loc, lot_id=src_lot), 10.0, places=2)
        self.assertAlmostEqual(self.env['stock.quant']._get_available_quantity(self.syrup_prod, self.stock_loc, lot_id=syrup_lot), 15.0, places=2)
        self.assertAlmostEqual(self.env['stock.quant']._get_available_quantity(self.biscuit_prod, self.stock_loc, lot_id=out_lot), 45.0, places=2)

        # Views open cleanly
        Form(rwk)
        Form(out_lot.with_user(self.env.user))
        Form(src_lot.with_user(self.env.user))

    def test_02_non_rejected_lot_refused_and_gap_flagged(self):
        rel_lot = self._make_lot(self.biscuit_prod, 'REL-2026-01', qa_state='released', exp_days=20, qty=50.0)
        rwk_bad = self.env['fp.rework.order'].with_user(self.operator).create({
            'source_product_id': self.biscuit_prod.id,
            'source_lot_id': rel_lot.id,
            'source_qty': 20.0,
            'output_product_id': self.biscuit_prod.id,
            'output_qty': 20.0,
            'rework_reason': 'Test non-rejected',
        })
        with self.assertRaisesRegex(UserError, 'Only rejected lots'):
            rwk_bad.action_start()

        # Mass balance gap over limit flagged & justified
        rej_lot = self._make_lot(self.biscuit_prod, 'REJ-2026-02', qa_state='rejected', exp_days=20, qty=50.0)
        rwk_gap = self.env['fp.rework.order'].with_user(self.operator).create({
            'source_product_id': self.biscuit_prod.id,
            'source_lot_id': rej_lot.id,
            'source_qty': 50.0,
            'output_product_id': self.biscuit_prod.id,
            'output_qty': 40.0,  # 20% gap
            'limit_pct': 2.0,
            'rework_reason': 'Test gap',
        })
        rwk_gap.action_start()
        rwk_gap.action_done()
        self.assertEqual(rwk_gap.mb_state, 'flagged')
        rwk_gap.with_user(self.fp_manager).write({'mb_reason': 'Verified moisture loss'})
        rwk_gap.with_user(self.fp_manager).action_justify_gap()
        self.assertEqual(rwk_gap.mb_state, 'justified')

    def test_03_rework_limit_blocks_over_max(self):
        # Product allows max 10% rework
        self.biscuit_prod.product_tmpl_id.fp_max_rework_pct = 10.0
        rej_lot = self._make_lot(self.biscuit_prod, 'REJ-LIM-01', qa_state='rejected', exp_days=15, qty=50.0)
        fresh_lot = self._make_lot(self.biscuit_prod, 'REL-LIM-01', qa_state='released', exp_days=20, qty=100.0)

        # 20 kg rework + 30 kg fresh = 40% > 10% -> blocked!
        rwk_over = self.env['fp.rework.order'].with_user(self.operator).create({
            'source_product_id': self.biscuit_prod.id,
            'source_lot_id': rej_lot.id,
            'source_qty': 20.0,
            'output_product_id': self.biscuit_prod.id,
            'output_qty': 50.0,
            'rework_type': 'reblend',
            'rework_reason': 'Over limit test',
            'added_line_ids': [
                Command.create({'product_id': self.biscuit_prod.id, 'lot_id': fresh_lot.id, 'qty': 30.0}),
            ],
        })
        self.assertAlmostEqual(rwk_over.rework_pct, 40.0, places=2)
        self.assertTrue(rwk_over.rework_limit_exceeded)
        with self.assertRaisesRegex(UserError, 'Rework limit exceeded'):
            rwk_over.action_start()

        # 4 kg rework + 36 kg fresh = 10% <= 10% -> allowed!
        rwk_ok = self.env['fp.rework.order'].with_user(self.operator).create({
            'source_product_id': self.biscuit_prod.id,
            'source_lot_id': rej_lot.id,
            'source_qty': 4.0,
            'output_product_id': self.biscuit_prod.id,
            'output_qty': 40.0,
            'rework_type': 'reblend',
            'rework_reason': 'Within limit test',
            'added_line_ids': [
                Command.create({'product_id': self.biscuit_prod.id, 'lot_id': fresh_lot.id, 'qty': 36.0}),
            ],
        })
        self.assertAlmostEqual(rwk_ok.rework_pct, 10.0, places=2)
        self.assertFalse(rwk_ok.rework_limit_exceeded)
        rwk_ok.action_start()
        rwk_ok.action_done()
        self.assertEqual(rwk_ok.state, 'done')

        # Prohibited product (0%) blocks all rework
        self.plain_biscuit.product_tmpl_id.fp_rework_prohibited = True
        rej_plain = self._make_lot(self.plain_biscuit, 'REJ-PROH-01', qa_state='rejected', exp_days=15, qty=10.0)
        rwk_proh = self.env['fp.rework.order'].with_user(self.operator).create({
            'source_product_id': self.plain_biscuit.id,
            'source_lot_id': rej_plain.id,
            'source_qty': 5.0,
            'output_product_id': self.plain_biscuit.id,
            'output_qty': 5.0,
            'rework_reason': 'Prohibited test',
        })
        with self.assertRaisesRegex(UserError, 'Rework is prohibited'):
            rwk_proh.action_start()
