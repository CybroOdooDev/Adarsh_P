# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

from odoo import fields
from odoo.tests import tagged

from odoo.addons.fp_recipe.tests.common import FpRecipeCommon


@tagged('post_install', '-at_install')
class TestFinishedExpiry(FpRecipeCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for xmlid in ('fp_safety.group_fp_safety_sanitation', 'fp_production.group_fp_weigh_dispense'):
            grp = cls.env.ref(xmlid, raise_if_not_found=False)
            if grp:
                cls.env.ref('base.group_user').sudo().implied_ids -= grp

        cls.operator = cls.env['res.users'].create({
            'name': 'Expiry Operator', 'login': 'fp_exp_op', 'email': 'exp_op@example.com',
            'group_ids': [(6, 0, [cls.env.ref('fp_base.group_fp_user').id])],
        })
        cls.plant = cls.env['stock.warehouse'].search([('company_id', '=', cls.env.company.id)], limit=1)
        cls.stock_loc = cls.plant.lot_stock_id

        cls.flour.write({'tracking': 'lot', 'use_expiration_date': True})
        cls.sugar.write({'tracking': 'lot', 'use_expiration_date': True})
        cls.finished_product.product_tmpl_id.write({
            'use_expiration_date': True,
            'expiration_time': 30,
            'use_time': 5,
            'removal_time': 3,
            'alert_time': 7,
        })
        cls.env['fp.quality.test.template'].create({
            'name': 'Expiry Biscuit finished', 'check_type': 'finished', 'product_id': cls.finished_product.id,
            'blocking': False,
            'line_ids': [(0, 0, {'name': 'Moisture', 'test_type': 'numeric', 'unit': '%',
                                 'has_min': True, 'min_value': 2.0, 'has_max': True, 'max_value': 4.0})],
        })

    def _produce_with_lots(self, flour_exp_days=90, sugar_exp_days=90):
        _recipe, version = self._create_basic_recipe_version()
        version.with_user(self.rnd_user).action_move_to_trial()
        version.with_user(self.qa_user).action_approve('Trial passed')
        version.with_user(self.qa_user).action_activate('Release')

        order = self.env['mrp.production'].create({
            'product_id': self.finished_product.id,
            'bom_id': version.bom_id.id,
            'product_qty': 100.0,
        })
        order.action_confirm()

        now = fields.Datetime.now()
        for prod, days, name in (
            (self.flour, flour_exp_days, f'EXP-FLR-{flour_exp_days}'),
            (self.sugar, sugar_exp_days, f'EXP-SUG-{sugar_exp_days}'),
        ):
            lot = self.env['stock.lot'].create({
                'name': name, 'product_id': prod.id, 'company_id': self.env.company.id,
                'fp_qa_state': 'released',
                'expiration_date': now + timedelta(days=days) if days is not None else False,
            })
            self.env['stock.quant']._update_available_quantity(prod, self.stock_loc, 500.0, lot_id=lot)
            move = order.move_raw_ids.filtered(lambda m, p=prod: m.product_id == p)[:1]
            if move.move_line_ids:
                move.move_line_ids[:1].write({'lot_id': lot.id, 'quantity': move.product_uom_qty, 'picked': True})
            else:
                self.env['stock.move.line'].create({
                    'move_id': move.id, 'production_id': order.id, 'product_id': prod.id,
                    'product_uom_id': move.product_uom.id, 'location_id': move.location_id.id,
                    'location_dest_id': move.location_dest_id.id,
                    'lot_id': lot.id, 'quantity': move.product_uom_qty, 'picked': True,
                })

        for stage in order.fp_stage_ids.sorted('sequence'):
            stage.with_user(self.operator).action_start()
            for param in stage.parameter_ids:
                self.env['fp.process.reading'].with_user(self.operator).create({
                    'stage_id': stage.id, 'stage_parameter_id': param.id, 'value': 5.0,
                }).action_confirm()
            if stage.state == 'in_progress' and not stage.output_qty:
                stage.with_user(self.operator).write({'output_qty': stage.expected_qty or stage.input_qty})
            stage.with_user(self.operator).action_complete()

        order.button_mark_done()
        return order

    def test_01_shelf_life_from_production_date(self):
        order = self._produce_with_lots(flour_exp_days=90, sugar_exp_days=60)
        lot = order.fp_lot_id
        expected = order.date_finished + timedelta(days=30)
        self.assertAlmostEqual(
            lot.expiration_date.timestamp(), expected.timestamp(), delta=5,
            msg="Finished lot expiry uses production date + 30d shelf life when ingredients expire later")
        self.assertAlmostEqual(lot.alert_date.timestamp(), (expected - timedelta(days=7)).timestamp(), delta=5)
        self.assertAlmostEqual(lot.removal_date.timestamp(), (expected - timedelta(days=3)).timestamp(), delta=5)
        self.assertAlmostEqual(lot.use_date.timestamp(), (expected - timedelta(days=5)).timestamp(), delta=5)

    def test_02_capped_by_earliest_ingredient_expiry(self):
        order = self._produce_with_lots(flour_exp_days=90, sugar_exp_days=10)
        lot = order.fp_lot_id
        sugar_lot = order.move_raw_ids.filtered(lambda m: m.product_id == self.sugar).move_line_ids[:1].lot_id
        self.assertAlmostEqual(
            lot.expiration_date.timestamp(), sugar_lot.expiration_date.timestamp(), delta=5,
            msg="Finished lot expiry must be capped by earliest ingredient expiry (10d < 30d)")
        self.assertAlmostEqual(
            lot.alert_date.timestamp(), (sugar_lot.expiration_date - timedelta(days=7)).timestamp(), delta=5)
        self.assertIn('capped', ' '.join(order.message_ids.mapped('body')).lower())

    def test_03_ingredients_without_expiry_still_use_shelf_life(self):
        order = self._produce_with_lots(flour_exp_days=None, sugar_exp_days=None)
        lot = order.fp_lot_id
        expected = order.date_finished + timedelta(days=30)
        self.assertAlmostEqual(lot.expiration_date.timestamp(), expected.timestamp(), delta=5)
