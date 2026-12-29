from odoo.exceptions import UserError
from odoo.tests import tagged, Form
from .common import FpRecipeCommon


@tagged('post_install', '-at_install')
class TestSubstituteUnsavedIngredient(FpRecipeCommon):

    def test_01_substitute_for_ingredient_added_in_same_save(self):
        """Ingredient and its substitute added together on a saved version, without saving first."""
        egg = self.env['product.template'].create({'name': 'Egg test', 'fp_is_ingredient': True, 'fp_is_food': True}).product_variant_id
        _recipe, version = self._create_basic_recipe_version()
        version.write({
            'line_ids': [(0, 0, {'line_type': 'ingredient', 'product_id': egg.id, 'quantity': 19.0, 'uom_id': self.kg_uom.id})],
            'substitute_ids': [(0, 0, {'original_product_id': egg.id, 'substitute_product_id': self.sugar.id, 'ratio': 1.0})],
        })
        sub = version.substitute_ids.filtered(lambda s: s.original_product_id == egg)
        self.assertEqual(sub.line_id.product_id, egg)

    def test_02_substitute_for_product_not_on_version_is_refused(self):
        """Choosing an ingredient that is not on the recipe gives a clear message at save."""
        lonely = self.env['product.template'].create({'name': 'Lonely ingredient', 'fp_is_ingredient': True, 'fp_is_food': True}).product_variant_id
        _recipe, version = self._create_basic_recipe_version()
        with self.assertRaisesRegex(UserError, 'is not an ingredient on this recipe version'):
            version.write({
                'substitute_ids': [(0, 0, {'original_product_id': lonely.id, 'substitute_product_id': self.sugar.id, 'ratio': 1.0})],
            })

    def test_03_substitute_dialog_links_the_ingredient_line(self):
        """The substitute form asks for the original ingredient; its recipe line is linked on save."""
        _recipe, version = self._create_basic_recipe_version()
        sugar_line = version.line_ids.filtered(lambda l: l.product_id == self.sugar)[:1]
        with Form(self.env['fp.recipe.substitute'].with_context(default_version_id=version.id),
                  view='fp_recipe.fp_recipe_substitute_view_form') as f:
            f.original_product_id = self.sugar
            f.substitute_product_id = self.butter
            f.ratio = 1.0
            sub = f.save()
        self.assertEqual(sub.line_id, sugar_line)
        self.assertEqual(sub.original_product_id, self.sugar)
