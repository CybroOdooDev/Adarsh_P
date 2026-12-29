# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from .common import FpRecipeCommon


@tagged('post_install', '-at_install')
class TestRecipeScalingAndCompare(FpRecipeCommon):

    def test_01_scaling_by_output_and_limiting_ingredient(self):
        """Scenario 5: Scale 500 kg order & scale by 120 kg of flour."""
        _recipe, v1 = self._create_basic_recipe_version(batch_size=500.0, target_yield=80.0)
        # Base batch = 500 kg input (300 flour, 150 sugar, 50 almond) -> 400 kg output at 80% yield.
        # Scale for 500 kg wanted output -> scale_factor = (500 / 500) / 0.8 = 1.25
        scaled_out = v1.scale_by_output(500.0)
        self.assertAlmostEqual(scaled_out['scale_factor'], 1.25, places=4)
        self.assertAlmostEqual(scaled_out['expected_output_qty'], 500.0, places=2)
        qty_by_prod = {row['product_id']: row['scaled_qty'] for row in scaled_out['lines']}
        self.assertAlmostEqual(qty_by_prod[self.flour.id], 375.0, places=2)
        self.assertAlmostEqual(qty_by_prod[self.sugar.id], 187.5, places=2)
        self.assertAlmostEqual(qty_by_prod[self.almond.id], 62.5, places=2)

        # Scale by limiting ingredient: 120 kg of flour (base 300 kg) -> factor = 0.4
        scaled_ing = v1.scale_by_ingredient(self.flour, 120.0)
        self.assertAlmostEqual(scaled_ing['scale_factor'], 0.4, places=4)
        self.assertEqual(scaled_ing['limiting_product_id'], self.flour.id)
        self.assertAlmostEqual(scaled_ing['expected_output_qty'], 160.0, places=2)
        qty_by_prod_ing = {row['product_id']: row['scaled_qty'] for row in scaled_ing['lines']}
        self.assertAlmostEqual(qty_by_prod_ing[self.flour.id], 120.0, places=2)
        self.assertAlmostEqual(qty_by_prod_ing[self.sugar.id], 60.0, places=2)
        self.assertAlmostEqual(qty_by_prod_ing[self.almond.id], 20.0, places=2)

        # Wizard produces matching lines
        wizard = self.env['fp.recipe.scale.wizard'].with_user(self.planner_user).create({
            'version_id': v1.id,
            'mode': 'ingredient',
            'limiting_line_id': v1.line_ids.filtered(lambda l: l.product_id == self.flour).id,
            'available_qty': 120.0,
            'ingredient_uom_id': self.kg_uom.id,
        })
        self.assertAlmostEqual(wizard.scale_factor, 0.4, places=4)
        self.assertEqual(wizard.limiting_product_id, self.flour)
        self.assertEqual(len(wizard.line_ids), 3)

    def test_02_version_comparison_and_chatter(self):
        """Task R3: Pick two versions to see differences, plus chatter & activities."""
        recipe, v1 = self._create_basic_recipe_version(batch_size=500.0, target_yield=100.0)
        v1.with_user(self.qa_user).action_approve('Approve v1')

        action = v1.with_user(self.rnd_user).action_new_version()
        v2 = self.env['fp.recipe.version'].browse(action['res_id'])
        # Modify flour qty, remove almond, add butter
        flour_line = v2.line_ids.filtered(lambda l: l.product_id == self.flour)
        almond_line = v2.line_ids.filtered(lambda l: l.product_id == self.almond)
        flour_line.with_user(self.rnd_user).write({'quantity': 320.0})
        almond_line.with_user(self.rnd_user).unlink()
        self.env['fp.recipe.line'].with_user(self.rnd_user).create({
            'version_id': v2.id,
            'line_type': 'ingredient',
            'product_id': self.butter.id,
            'quantity': 30.0,
            'uom_id': self.kg_uom.id,
        })
        v2.with_user(self.rnd_user).write({'target_yield_pct': 95.0})
        v2.with_user(self.qa_user).action_approve('Nut-free butter version')

        wizard = self.env['fp.recipe.compare.wizard'].with_user(self.qa_user).create({
            'recipe_id': recipe.id,
            'version_a_id': v1.id,
            'version_b_id': v2.id,
        })
        self.assertTrue(wizard.has_differences)
        changes = {row.product_id.id: row.change_type for row in wizard.line_diff_ids}
        self.assertEqual(changes[self.flour.id], 'modified')
        self.assertEqual(changes[self.almond.id], 'removed')
        self.assertEqual(changes[self.butter.id], 'added')
        self.assertEqual(changes[self.sugar.id], 'unchanged')
        self.assertIn('Target Yield', wizard.summary_html)
        self.assertIn('Tree nuts', wizard.summary_html)
        self.assertIn('Milk', wizard.summary_html)

        # Chatter & activity on recipe
        recipe.with_user(self.rnd_user).message_post(body='Customer asked for nut-free trial')
        recipe.with_user(self.qa_user).activity_schedule(
            'mail.mail_activity_data_todo', summary='Review nut-free label', user_id=self.qa_user.id,
        )
        self.assertTrue(recipe.message_ids)
        self.assertTrue(recipe.activity_ids)
