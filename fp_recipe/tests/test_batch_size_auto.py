from odoo.exceptions import ValidationError
from odoo.tests import tagged
from .common import FpRecipeCommon


@tagged('post_install', '-at_install')
class TestBatchSizeManual(FpRecipeCommon):

    def _version_with_lines(self, quantities, batch_size=None):
        recipe = self.env['fp.recipe'].create({
            'name': 'Batch manual test',
            'product_tmpl_id': self.finished_product.product_tmpl_id.id,
        })
        vals = {
            'recipe_id': recipe.id,
            'uom_id': self.kg_uom.id,
            'formulation_mode': 'quantity',
            'target_yield_pct': 100.0,
        }
        if batch_size is not None:
            vals['batch_size'] = batch_size
        version = self.env['fp.recipe.version'].create(vals)
        for product, qty in quantities:
            self.env['fp.recipe.line'].create({
                'version_id': version.id,
                'line_type': 'ingredient',
                'product_id': product.id,
                'quantity': qty,
                'uom_id': self.kg_uom.id,
            })
        return version

    def test_01_batch_size_is_manual_not_recomputed(self):
        version = self._version_with_lines([(self.sugar, 10.0), (self.butter, 20.0)])
        self.assertEqual(version.batch_size, 1.0)
        self.assertEqual(version.total_ingredient_qty, 30.0)
        version.write({'batch_size': 100.0})
        version.line_ids.filtered(lambda l: l.product_id == self.sugar).write({'quantity': 15.0})
        self.assertEqual(version.batch_size, 100.0)
        self.assertEqual(version.total_ingredient_qty, 35.0)
        self.assertEqual(version.expected_output_qty, 100.0)

    def test_02_explicit_batch_is_preserved(self):
        version = self._version_with_lines([(self.sugar, 10.0)], batch_size=250.0)
        self.assertEqual(version.batch_size, 250.0)
        self.assertEqual(version.expected_output_qty, 250.0)

    def test_03_zero_or_negative_batch_size_refused(self):
        with self.assertRaises(ValidationError):
            self._version_with_lines([(self.sugar, 10.0)], batch_size=0.0)
        version = self._version_with_lines([(self.sugar, 10.0)], batch_size=50.0)
        with self.assertRaises(ValidationError):
            version.write({'batch_size': 0.0})
        with self.assertRaises(ValidationError):
            version.write({'batch_size': -5.0})
