# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import Form, tagged

from odoo.addons.fp_recipe.tests.common import FpRecipeCommon


@tagged('post_install', '-at_install')
class TestWeighDispense(FpRecipeCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Isolate weigh-up tests from line sanitation (fp_safety)
        sanitation = cls.env.ref('fp_safety.group_fp_safety_sanitation', raise_if_not_found=False)
        if sanitation:
            cls.env.ref('base.group_user').sudo().implied_ids -= sanitation
        # Ensure weigh-up feature group is enabled
        cls.weigh_group = cls.env.ref('fp_production.group_fp_weigh_dispense')
        cls.env.ref('base.group_user').sudo().implied_ids |= cls.weigh_group

        cls.operator = cls.env['res.users'].create({
            'name': 'Weigh Operator', 'login': 'fp_weigh_op', 'email': 'weigh_op@example.com',
            'group_ids': [(6, 0, [cls.env.ref('fp_base.group_fp_user').id])],
        })
        cls.supervisor = cls.env['res.users'].create({
            'name': 'Weigh Supervisor', 'login': 'fp_weigh_sup', 'email': 'weigh_sup@example.com',
            'group_ids': [(6, 0, [cls.env.ref('fp_base.group_fp_manager').id])],
        })
        cls.fp_manager = cls.env['res.users'].create({
            'name': 'Weigh FP Manager', 'login': 'fp_weigh_mgr', 'email': 'weigh_mgr@example.com',
            'group_ids': [(6, 0, [cls.env.ref('fp_base.group_fp_manager').id])],
        })

        cls.plant = cls.env['stock.warehouse'].search([('company_id', '=', cls.env.company.id)], limit=1)
        cls.stock_loc = cls.plant.lot_stock_id

        # Track flour by lots for barcode / expiry / quarantine / hold / FEFO tests
        cls.flour.write({'tracking': 'lot'})

        cls.finished_template = cls.env['fp.quality.test.template'].create({
            'name': 'Weigh Biscuit finished', 'check_type': 'finished', 'product_id': cls.finished_product.id,
            'blocking': False,
            'line_ids': [(0, 0, {'name': 'Moisture', 'test_type': 'numeric', 'unit': '%',
                                 'has_min': True, 'min_value': 2.0, 'has_max': True, 'max_value': 4.0})],
        })

    def _active_version(self, flour_tol=2.0, sugar_tol=0.0, link_stage=False):
        recipe, version = self._create_basic_recipe_version()
        flour_line = version.line_ids.filtered(lambda l: l.product_id == self.flour)
        sugar_line = version.line_ids.filtered(lambda l: l.product_id == self.sugar)
        mixing = version.stage_ids.sorted('sequence')[0]
        if flour_line:
            vals = {'tolerance_pct': flour_tol}
            if link_stage:
                vals['operation_id'] = mixing.id
            flour_line.write(vals)
        if sugar_line:
            sugar_line.write({'tolerance_pct': sugar_tol})
        version.with_user(self.rnd_user).action_move_to_trial()
        version.with_user(self.qa_user).action_approve('Trial passed')
        version.with_user(self.qa_user).action_activate('Release to production')
        return recipe, version

    def _order(self, version=None, qty=250.0, confirm=True):
        if not version:
            _recipe, version = self._active_version()
        order = self.env['mrp.production'].create({
            'product_id': self.finished_product.id,
            'bom_id': version.bom_id.id,
            'product_qty': qty,
        })
        if confirm:
            order.action_confirm()
        return order

    def _make_lot(self, product, name, qa_state='released', exp_days=30, qty=500.0):
        lot = self.env['stock.lot'].create({
            'name': name,
            'product_id': product.id,
            'company_id': self.env.company.id,
            'fp_qa_state': qa_state,
            'expiration_date': fields.Datetime.now() + timedelta(days=exp_days) if exp_days is not None else False,
        })
        if qty:
            self.env['stock.quant']._update_available_quantity(product, self.stock_loc, qty, lot_id=lot)
        return lot

    # ------------------------------------------------------------------
    # 1. MO confirm generates weigh-up lines & snapshots tolerance
    # ------------------------------------------------------------------
    def test_01_confirm_generates_weigh_lines_and_fallback(self):
        self.env['ir.config_parameter'].sudo().set_param('fp_production.weigh_default_tolerance_pct', str(1.5))
        _recipe, version = self._active_version(flour_tol=2.0, sugar_tol=0.0)
        order = self._order(version=version, qty=250.0, confirm=True)

        flour_w = order.fp_weigh_line_ids.filtered(lambda l: l.product_id == self.flour)
        sugar_w = order.fp_weigh_line_ids.filtered(lambda l: l.product_id == self.sugar)
        self.assertTrue(flour_w, "Weigh line created for flour")
        self.assertTrue(sugar_w, "Weigh line created for sugar")
        self.assertEqual(flour_w.tolerance_pct, 2.0, "Snapshots recipe tolerance")
        self.assertAlmostEqual(flour_w.min_qty, flour_w.target_qty * 0.98, places=4)
        self.assertAlmostEqual(flour_w.max_qty, flour_w.target_qty * 1.02, places=4)
        self.assertEqual(sugar_w.tolerance_pct, 1.5, "Falls back to default tolerance when recipe is 0.0")
        expected_count = len(order.move_raw_ids.filtered(lambda m: m.state != 'cancel' and m.product_uom_qty > 0))
        self.assertEqual(order.fp_weigh_count, expected_count)

        # Editing tolerance_pct while pending updates min_qty and max_qty
        sugar_w.write({'tolerance_pct': 2.0})
        self.assertAlmostEqual(sugar_w.min_qty, sugar_w.target_qty * 0.98, places=4)
        self.assertAlmostEqual(sugar_w.max_qty, sugar_w.target_qty * 1.02, places=4)

    # ------------------------------------------------------------------
    # 2. Lot barcode scan & blocked lots (wrong product, expired, quarantine, hold)
    # ------------------------------------------------------------------
    def test_02_lot_scan_and_blocking_checks(self):
        order = self._order()
        flour_w = order.fp_weigh_line_ids.filtered(lambda l: l.product_id == self.flour)

        good_lot = self._make_lot(self.flour, 'FLR-GOOD', qa_state='released', exp_days=30)
        expired_lot = self._make_lot(self.flour, 'FLR-EXP', qa_state='released', exp_days=-2)
        quar_lot = self._make_lot(self.flour, 'FLR-QUAR', qa_state='quarantine', exp_days=30)
        held_lot = self._make_lot(self.flour, 'FLR-HOLD', qa_state='released', exp_days=30)
        self.env['fp.hold'].create({
            'lot_id': held_lot.id,
            'reason_id': self.env.ref('fp_base.hold_reason_qc_failed').id,
        })
        other_lot = self._make_lot(self.sugar, 'SUG-LOT', qa_state='released', exp_days=30)

        # Valid lot passes checks
        flour_w.write({'lot_id': good_lot.id, 'actual_qty': flour_w.target_qty})
        flour_w.with_user(self.operator).action_confirm_weight()
        self.assertEqual(flour_w.state, 'weighed')

        # Direct assignment of bad lots blocked on confirm
        order2 = self._order()
        flour_w2 = order2.fp_weigh_line_ids.filtered(lambda l: l.product_id == self.flour)
        for bad_lot, msg in (
            (other_lot, 'belongs to'),
            (expired_lot, 'expired'),
            (quar_lot, 'quarantine'),
            (held_lot, 'on hold'),
        ):
            flour_w2.write({'lot_id': bad_lot.id, 'actual_qty': flour_w2.target_qty})
            with self.assertRaisesRegex(UserError, msg):
                flour_w2.with_user(self.operator).action_confirm_weight()

    # ------------------------------------------------------------------
    # 3. FEFO warning
    # ------------------------------------------------------------------
    def test_03_fefo_warning(self):
        order = self._order()
        flour_w = order.fp_weigh_line_ids.filtered(lambda l: l.product_id == self.flour)
        self._make_lot(self.flour, 'FLR-EARLY', qa_state='released', exp_days=10, qty=50.0)
        later = self._make_lot(self.flour, 'FLR-LATE', qa_state='released', exp_days=60, qty=50.0)
        flour_w.lot_id = later
        self.assertTrue(flour_w.fefo_warning)
        self.assertIn('FLR-EARLY', flour_w.fefo_warning)

    # ------------------------------------------------------------------
    # 4. Within tolerance (exact boundaries) auto-accepts, locks, syncs move line
    # ------------------------------------------------------------------
    def test_04_within_tolerance_auto_accepts_and_syncs(self):
        order = self._order()
        flour_w = order.fp_weigh_line_ids.filtered(lambda l: l.product_id == self.flour)
        lot = self._make_lot(self.flour, 'FLR-OK')

        # Exact min boundary passes
        flour_w.with_user(self.operator).write({'lot_id': lot.id, 'actual_qty': flour_w.min_qty})
        flour_w.with_user(self.operator).action_confirm_weight()
        self.assertEqual(flour_w.state, 'weighed')
        self.assertEqual(flour_w.result, 'pass')
        self.assertEqual(flour_w.weighed_by_id, self.operator)
        self.assertTrue(flour_w.sync_move_line_id)
        self.assertEqual(flour_w.sync_move_line_id.lot_id, lot)
        self.assertAlmostEqual(flour_w.sync_move_line_id.quantity, flour_w.min_qty, places=4)

        # Locked after accept
        with self.assertRaises(UserError):
            flour_w.with_user(self.operator).write({'actual_qty': flour_w.target_qty})

    # ------------------------------------------------------------------
    # 5. Tare + Gross -> Net computation
    # ------------------------------------------------------------------
    def test_05_tare_gross_net(self):
        order = self._order()
        flour_w = order.fp_weigh_line_ids.filtered(lambda l: l.product_id == self.flour)
        lot = self._make_lot(self.flour, 'FLR-TARE')

        with self.assertRaisesRegex(ValidationError, 'Gross weight must be greater than tare weight'):
            flour_w.write({'lot_id': lot.id, 'tare_weight': 2.5, 'gross_weight': 2.0})
        with self.assertRaisesRegex(ValidationError, 'Gross weight must be greater than tare weight'):
            flour_w.write({'lot_id': lot.id, 'tare_weight': 2.5, 'gross_weight': 2.5})

        flour_w.write({'lot_id': lot.id, 'tare_weight': 2.5, 'gross_weight': 2.5 + flour_w.target_qty})
        self.assertAlmostEqual(flour_w.actual_qty, flour_w.target_qty, places=4)
        flour_w.with_user(self.operator).action_confirm_weight()
        self.assertEqual(flour_w.state, 'weighed')

    # ------------------------------------------------------------------
    # 6 & 7. Out of tolerance blocks MO, blocks self-approval, supervisor approves
    # ------------------------------------------------------------------
    def test_06_out_of_tolerance_and_supervisor_approval(self):
        order = self._order()
        flour_w = order.fp_weigh_line_ids.filtered(lambda l: l.product_id == self.flour)
        sugar_w = order.fp_weigh_line_ids.filtered(lambda l: l.product_id == self.sugar)
        lot = self._make_lot(self.flour, 'FLR-OVER')

        # Complete sugar within tolerance first
        sugar_lot = self._make_lot(self.sugar, 'SUG-OK') if self.sugar.tracking == 'lot' else False
        sugar_w.with_user(self.operator).write({
            'lot_id': sugar_lot.id if sugar_lot else False,
            'actual_qty': sugar_w.target_qty,
        })
        sugar_w.with_user(self.operator).action_confirm_weight()

        # Supervisor weighs flour OVER tolerance
        over_qty = flour_w.max_qty + 5.0
        flour_w.with_user(self.supervisor).write({'lot_id': lot.id, 'actual_qty': over_qty})
        flour_w.with_user(self.supervisor).action_confirm_weight()
        self.assertEqual(flour_w.state, 'needs_approval')
        self.assertEqual(flour_w.result, 'over')

        # Two-person rule: supervisor cannot approve their own weighing
        with self.assertRaisesRegex(UserError, 'second person'):
            flour_w.with_user(self.supervisor).action_approve('Self approve')

        # MO done gate is blocked while awaiting approval
        with self.assertRaisesRegex(UserError, 'Supervisor approval required'):
            order.button_mark_done()

        # Second person (fp_manager) approves via wizard
        wiz = Form(self.env['fp.weigh.approval.wizard'].with_user(self.fp_manager).with_context(
            default_line_id=flour_w.id))
        wiz.decision = 'approve'
        wiz.reason = 'Accepted for trial adjustment'
        wiz.save().action_confirm()

        self.assertEqual(flour_w.state, 'approved')
        self.assertEqual(flour_w.approved_by_id, self.fp_manager)
        self.assertEqual(flour_w.sync_move_line_id.lot_id, lot)
        self.assertAlmostEqual(flour_w.sync_move_line_id.quantity, over_qty, places=4)

        # Audit override logged
        override = self.env['fp.override'].search([
            ('event', '=', 'weigh_tolerance'), ('res_id', '=', flour_w.id),
        ])
        self.assertTrue(override)

    # ------------------------------------------------------------------
    # 8. Supervisor rejection clones fresh re-weigh line
    # ------------------------------------------------------------------
    def test_07_reject_spawns_reweigh(self):
        order = self._order()
        flour_w = order.fp_weigh_line_ids.filtered(lambda l: l.product_id == self.flour)
        lot = self._make_lot(self.flour, 'FLR-UNDER')
        flour_w.with_user(self.operator).write({'lot_id': lot.id, 'actual_qty': flour_w.min_qty - 5.0})
        flour_w.with_user(self.operator).action_confirm_weight()
        self.assertEqual(flour_w.state, 'needs_approval')
        self.assertEqual(flour_w.result, 'under')

        reweigh = flour_w.with_user(self.supervisor).action_reject('Under-weighed, scoop again')
        self.assertEqual(flour_w.state, 'rejected')
        self.assertEqual(len(reweigh), 1)
        self.assertEqual(reweigh.state, 'pending')
        self.assertEqual(reweigh.rejected_from_id, flour_w)
        self.assertAlmostEqual(reweigh.target_qty, flour_w.target_qty, places=4)

        # Re-weigh within tolerance resolves
        reweigh.with_user(self.operator).write({'lot_id': lot.id, 'actual_qty': reweigh.target_qty})
        reweigh.with_user(self.operator).action_confirm_weight()
        self.assertEqual(reweigh.state, 'weighed')

    # ------------------------------------------------------------------
    # 9. Split-lot weighing enforces remaining move tolerance band
    # ------------------------------------------------------------------
    def test_09_split_lot_weighing(self):
        order = self._order()
        flour_w = order.fp_weigh_line_ids.filtered(lambda l: l.product_id == self.flour)
        lot1 = self._make_lot(self.flour, 'FLR-P1', qty=100.0)
        lot2 = self._make_lot(self.flour, 'FLR-P2', qty=500.0)

        first_qty = flour_w.target_qty * 0.4
        flour_w.with_user(self.operator).write({'lot_id': lot1.id, 'actual_qty': first_qty})
        act = flour_w.with_user(self.operator).action_split_line()
        self.assertEqual(flour_w.state, 'weighed')
        self.assertTrue(flour_w.is_split_part)

        part2 = self.env['fp.weigh.line'].browse(act['res_id'])
        self.assertEqual(part2.split_from_id, flour_w)
        self.assertAlmostEqual(part2.target_qty, flour_w.target_qty - first_qty, places=4)
        self.assertAlmostEqual(part2.min_qty, max(0.0, flour_w.min_qty - first_qty), places=4)
        self.assertAlmostEqual(part2.max_qty, max(0.0, flour_w.max_qty - first_qty), places=4)

        part2.with_user(self.operator).write({'lot_id': lot2.id, 'actual_qty': part2.target_qty})
        part2.with_user(self.operator).action_confirm_weight()
        self.assertEqual(part2.state, 'weighed')

    # ------------------------------------------------------------------
    # 11. Stage start gate & ACL immutability
    # ------------------------------------------------------------------
    def test_10_stage_start_gate_and_acl(self):
        _recipe, version = self._active_version(flour_tol=2.0, link_stage=True)
        order = self._order(version=version)
        mixing = order.fp_stage_ids.sorted('sequence')[0]
        flour_w = order.fp_weigh_line_ids.filtered(lambda l: l.product_id == self.flour)
        self.assertEqual(flour_w.stage_id, mixing)

        # Stage start blocked while linked or unlinked weigh-up lines are pending
        with self.assertRaisesRegex(UserError, 'Complete weigh-up and dispensing before starting'):
            mixing.with_user(self.operator).action_start()

        # Operator completes flour (stage-linked), but sugar (unlinked) is still pending -> still blocked
        lot = self._make_lot(self.flour, 'FLR-GATE')
        flour_w.with_user(self.operator).write({'lot_id': lot.id, 'actual_qty': flour_w.target_qty})
        flour_w.with_user(self.operator).action_confirm_weight()
        with self.assertRaisesRegex(UserError, 'Complete weigh-up and dispensing before starting'):
            mixing.with_user(self.operator).action_start()

        # Operator completes remaining unlinked weigh-up lines -> stage start unblocks
        for wline in order.fp_weigh_line_ids.filtered(lambda l: l.state == 'pending'):
            wlot = self._make_lot(wline.product_id, f'LOT-{wline.id}') if wline.product_id.tracking == 'lot' else False
            wline.with_user(self.operator).write({
                'lot_id': wlot.id if wlot else False,
                'actual_qty': wline.target_qty,
            })
            wline.with_user(self.operator).action_confirm_weight()
        mixing.with_user(self.operator).action_start()
        self.assertEqual(mixing.state, 'in_progress')

        # Plain operator cannot delete weighed line or open approval wizard
        with self.assertRaises(AccessError):
            flour_w.with_user(self.operator).unlink()
        with self.assertRaises(UserError):
            flour_w.with_user(self.operator).action_approve('sneaky')

    # ------------------------------------------------------------------
    # 11. Plan button gate requires completed weigh-up
    # ------------------------------------------------------------------
    def test_11_button_plan_requires_weigh_up(self):
        order = self._order()
        with self.assertRaisesRegex(UserError, 'Complete weigh-up for:'):
            order.button_plan()

    # ------------------------------------------------------------------
    # 12. Consumption by lot: weighed lots consumed, held lots refused
    # ------------------------------------------------------------------
    def test_12_consumption_by_lot_and_post_weigh_hold(self):
        order = self._order()
        flour_w = order.fp_weigh_line_ids.filtered(lambda l: l.product_id == self.flour)
        lot1 = self._make_lot(self.flour, 'CON-F1', qty=500.0)
        lot_other = self._make_lot(self.flour, 'CON-F2', qty=500.0)

        # Weigh all ingredients within tolerance
        flour_w.with_user(self.operator).write({'lot_id': lot1.id, 'actual_qty': flour_w.target_qty})
        flour_w.with_user(self.operator).action_confirm_weight()
        for wline in order.fp_weigh_line_ids.filtered(lambda l: l.state == 'pending'):
            wlot = self._make_lot(wline.product_id, f'CON-{wline.id}', qty=500.0) if wline.product_id.tracking == 'lot' else False
            wline.with_user(self.operator).write({
                'lot_id': wlot.id if wlot else False,
                'actual_qty': wline.target_qty,
            })
            wline.with_user(self.operator).action_confirm_weight()
        self.assertEqual(flour_w.consumption_state, 'picked')

        # Run all process stages
        for stage in order.fp_stage_ids.sorted('sequence'):
            stage.with_user(self.operator).action_start()
            for param in stage.parameter_ids:
                self.env['fp.process.reading'].with_user(self.operator).create({
                    'stage_id': stage.id, 'stage_parameter_id': param.id,
                    'value': 65.0 if param.min_value else 5.0,
                }).action_confirm()
            if stage.state == 'in_progress' and not stage.output_qty:
                stage.with_user(self.operator).write({'output_qty': stage.expected_qty or stage.input_qty})
            stage.with_user(self.operator).action_complete()

        # 1) Post-weigh hold on weighed lot is refused at button_mark_done()
        hold = self.env['fp.hold'].create({
            'lot_id': lot1.id,
            'reason_id': self.env.ref('fp_base.hold_reason_qc_failed').id,
        })
        with self.assertRaisesRegex(UserError, 'on hold'):
            order.button_mark_done()
        hold.with_user(self.fp_manager).action_close(decision='release', reason='Cleared for production')

        # 2) Swapping move line to an unweighed lot is refused at button_mark_done()
        flour_ml = flour_w.sync_move_line_id
        flour_ml.sudo().write({'lot_id': lot_other.id})
        with self.assertRaisesRegex(UserError, 'do not match the weighed lot'):
            order.button_mark_done()
        flour_ml.sudo().write({'lot_id': lot1.id})

        # 3) Produce order -> weighed lot is consumed and consumption_state == 'consumed'
        order.button_mark_done()
        self.assertEqual(order.state, 'done')
        self.assertEqual(flour_w.consumption_state, 'consumed')
        self.assertEqual(flour_ml.state, 'done')
        self.assertEqual(flour_ml.lot_id, lot1)
        self.assertAlmostEqual(flour_ml.quantity, flour_w.actual_qty, places=4)
