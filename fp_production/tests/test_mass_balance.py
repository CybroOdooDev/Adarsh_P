# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo.exceptions import UserError
from odoo.tests import tagged

from odoo.addons.fp_recipe.tests.common import FpRecipeCommon


@tagged('post_install', '-at_install')
class TestMassBalance(FpRecipeCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for xmlid in ('fp_safety.group_fp_safety_sanitation', 'fp_production.group_fp_weigh_dispense'):
            grp = cls.env.ref(xmlid, raise_if_not_found=False)
            if grp:
                cls.env.ref('base.group_user').sudo().implied_ids -= grp
        mb_grp = cls.env.ref('fp_production.group_fp_mass_balance')
        cls.env.ref('base.group_user').sudo().implied_ids |= mb_grp

        cls.operator = cls.env['res.users'].create({
            'name': 'MB Operator', 'login': 'fp_mb_op', 'email': 'mb_op@example.com',
            'group_ids': [(6, 0, [cls.env.ref('fp_base.group_fp_user').id])],
        })
        cls.fp_manager = cls.env['res.users'].create({
            'name': 'MB Manager', 'login': 'fp_mb_mgr', 'email': 'mb_mgr@example.com',
            'group_ids': [(6, 0, [
                cls.env.ref('fp_base.group_fp_manager').id,
                cls.env.ref('mrp.group_mrp_user').id,
            ])],
        })
        cls.plant = cls.env['stock.warehouse'].search([('company_id', '=', cls.env.company.id)], limit=1)
        cls.stock_loc = cls.plant.lot_stock_id
        cls.byproduct = cls.env['product.product'].create({
            'name': 'Biscuit Crumbs', 'is_storable': True, 'uom_id': cls.kg_uom.id, 'fp_is_food': True,
        })
        cls.packaging_box = cls.env['product.product'].create({
            'name': 'Carton Box', 'is_storable': True, 'uom_id': cls.env.ref('uom.product_uom_unit').id,
        })
        cls.env['fp.quality.test.template'].create({
            'name': 'MB Biscuit finished', 'check_type': 'finished', 'product_id': cls.finished_product.id,
            'blocking': False,
            'line_ids': [(0, 0, {'name': 'Moisture', 'test_type': 'numeric', 'unit': '%',
                                 'has_min': True, 'min_value': 2.0, 'has_max': True, 'max_value': 4.0})],
        })

    def _create_mo(self, qty=100.0, with_byproduct=False, with_packaging=False):
        _recipe, version = self._create_basic_recipe_version()
        if with_packaging:
            self.env['fp.recipe.line'].create({
                'version_id': version.id, 'product_id': self.packaging_box.id,
                'quantity': 10.0, 'uom_id': self.packaging_box.uom_id.id, 'line_type': 'packaging',
            })
        version.with_user(self.rnd_user).action_move_to_trial()
        version.with_user(self.qa_user).action_approve('Trial passed')
        version.with_user(self.qa_user).action_activate('Release')

        if with_packaging:
            self.env['mrp.bom.line'].create({
                'bom_id': version.bom_id.id, 'product_id': self.packaging_box.id,
                'product_qty': 10.0, 'product_uom_id': self.packaging_box.uom_id.id,
            })
        if with_byproduct:
            self.env['mrp.bom.byproduct'].create({
                'bom_id': version.bom_id.id, 'product_id': self.byproduct.id,
                'product_qty': 5.0, 'product_uom_id': self.kg_uom.id,
            })

        order = self.env['mrp.production'].create({
            'product_id': self.finished_product.id,
            'bom_id': version.bom_id.id,
            'product_qty': qty,
        })
        order.action_confirm()
        for stage in order.fp_stage_ids.sorted('sequence'):
            stage.with_user(self.operator).action_start()
            for param in stage.parameter_ids:
                self.env['fp.process.reading'].with_user(self.operator).create({
                    'stage_id': stage.id, 'stage_parameter_id': param.id, 'value': 5.0,
                }).action_confirm()
            if stage.state == 'in_progress' and not stage.output_qty:
                stage.with_user(self.operator).write({'output_qty': stage.expected_qty or stage.input_qty})
            stage.with_user(self.operator).action_complete()
        return order

    def test_01_balanced_with_byproduct_waste_and_loss(self):
        self.env['ir.config_parameter'].sudo().set_param('fp_production.mass_balance_limit_pct', str(2.0))
        order = self._create_mo(qty=100.0, with_byproduct=True, with_packaging=True)
        # Input = 100 kg (flour + sugar, packaging box in Units excluded)
        # Output = 90 kg, By-product = 5 kg, Waste = 3 kg, Loss = 2 kg -> 0% gap
        order.qty_producing = 90.0
        order.set_qty_producing()
        # Keep raw moves at full 100 kg consumed
        for move in order.move_raw_ids.filtered(lambda m: m.product_id != self.packaging_box):
            move.write({'quantity': move.product_uom_qty, 'picked': True})
        byp_move = order.move_byproduct_ids[:1]
        byp_move.write({'quantity': 5.0, 'picked': True})
        order.write({'fp_mb_extra_waste_qty': 3.0, 'fp_mb_loss_qty': 2.0})
        order.with_context(skip_backorder=True, skip_consumption=True).button_mark_done()

        self.assertAlmostEqual(order.fp_mb_input_qty, 100.0, places=2)
        self.assertAlmostEqual(order.fp_mb_output_qty, 90.0, places=2)
        self.assertAlmostEqual(order.fp_mb_byproduct_qty, 5.0, places=2)
        self.assertAlmostEqual(order.fp_mb_waste_qty, 3.0, places=2)
        self.assertAlmostEqual(order.fp_mb_loss_qty, 2.0, places=2)
        self.assertAlmostEqual(order.fp_mb_gap_qty, 0.0, places=2)
        self.assertEqual(order.fp_mb_state, 'balanced')

    def test_02_gap_over_limit_flagged_and_justified(self):
        self.env['ir.config_parameter'].sudo().set_param('fp_production.mass_balance_limit_pct', str(2.0))
        order = self._create_mo(qty=100.0)
        # Produce only 85 kg out of 100 kg input -> 15% gap > 2% limit
        order.qty_producing = 85.0
        order.set_qty_producing()
        for move in order.move_raw_ids:
            move.write({'quantity': move.product_uom_qty, 'picked': True})
        order.with_context(skip_backorder=True, skip_consumption=True).button_mark_done()

        self.assertEqual(order.fp_mb_state, 'flagged')
        self.assertAlmostEqual(order.fp_mb_gap_qty, 15.0, places=2)
        self.assertAlmostEqual(order.fp_mb_gap_pct, 15.0, places=2)
        self.assertIn('Mass balance gap over limit', ' '.join(order.message_ids.mapped('body')))

        # Operator cannot justify; manager must give reason
        with self.assertRaises(UserError):
            order.with_user(self.operator).action_fp_justify_mass_balance()
        with self.assertRaisesRegex(UserError, 'Gap Justification'):
            order.with_user(self.fp_manager).action_fp_justify_mass_balance()

        order.with_user(self.fp_manager).write({'fp_mb_reason': 'Verified moisture loss during extended bake'})
        order.with_user(self.fp_manager).action_fp_justify_mass_balance()
        self.assertEqual(order.fp_mb_state, 'justified')
        self.assertEqual(order.fp_mb_justified_by_id, self.fp_manager)
        self.assertTrue(self.env['fp.override'].search([
            ('event', '=', 'mass_balance'), ('res_id', '=', order.id),
        ]))
