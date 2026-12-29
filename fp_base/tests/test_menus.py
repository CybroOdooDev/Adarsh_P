# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo.tests import Form, tagged

from .common import FpCommon


@tagged('post_install', '-at_install')
class TestMenus(FpCommon):

    def test_menu_layout_like_inventory(self):
        root = self.env.ref('fp_base.menu_fp_root')
        top = self.env['ir.ui.menu'].search([('parent_id', '=', root.id)], order='sequence, id')
        installed = set(self.env['ir.module.module'].sudo().search([('state', '=', 'installed')]).mapped('name'))
        expected = [
            'Operations', 'Products', 'Quality Control',
            'Non-Conformances and CAPA' if 'fp_safety' in installed else 'Non-Conformances',
            'Safety Control', 'Reporting', 'Configuration',
        ]
        # the menus of the other modules of the suite, each before the one it comes in front of
        for module, names, before in (
                ('fp_production', ['Production'], 'Products'), ('fp_recipe', ['Recipes'], 'Production'),
                ('fp_procurement', ['Procurement'], 'Recipes'),
                ('fp_procurement', ['Farmers and Collection'], 'Reporting'),
                ('fp_planning', ['Workforce and Planning'], 'Reporting')):
            if module in installed:
                position = expected.index(before if before in expected else 'Products')
                expected[position:position] = names
        self.assertEqual(top.mapped('name'), expected)
        self.assertEqual(root.action, self.env.ref('fp_base.fp_dashboard_action'))
        self.assertEqual(self.env.ref('fp_base.menu_fp_holds').parent_id, self.env.ref('fp_base.menu_fp_sec_qc'))
        self.assertEqual(self.env.ref('fp_base.menu_fp_ncr').parent_id, self.env.ref('fp_base.menu_fp_sec_qc'))
        self.assertEqual(self.env.ref('fp_base.menu_fp_expiry_alerts').parent_id, self.env.ref('fp_base.menu_fp_inventory'))
        self.assertEqual(root.action, self.env.ref('fp_base.fp_dashboard_action'))
        self.assertEqual(self.env.ref('fp_base.menu_fp_holds').parent_id, self.env.ref('fp_base.menu_fp_sec_qc'))
        self.assertEqual(self.env.ref('fp_base.menu_fp_ncr').parent_id, self.env.ref('fp_base.menu_fp_sec_qc'))
        self.assertEqual(self.env.ref('fp_base.menu_fp_expiry_alerts').parent_id, self.env.ref('fp_base.menu_fp_inventory'))
        operations = self.env.ref('fp_base.menu_fp_sec_operations')
        self.assertFalse(operations.action)
        self.assertIn('Transfers', operations.child_id.mapped('name'))
        receipts = self.env.ref('fp_base.menu_fp_receipts')
        self.assertEqual(receipts.parent_id.parent_id, operations)
        products = self.env.ref('fp_base.menu_fp_products')
        self.assertEqual(products.parent_id, self.env.ref('fp_base.menu_fp_sec_products'))
        self.assertEqual(products.action.res_model, 'product.template')
        locations = self.env.ref('fp_base.menu_fp_locations')
        self.assertEqual(locations.parent_id, self.env.ref('fp_base.menu_fp_cfg_warehouse'))

    def test_variants_menu_under_products(self):
        variants = self.env.ref('fp_base.menu_fp_variants')
        self.assertEqual(variants.parent_id, self.env.ref('fp_base.menu_fp_sec_products'))
        self.assertEqual(variants.action.res_model, 'product.product')
        found = self.env['product.product'].search([('fp_is_food', '=', True)])
        self.assertIn(self.product, found)

    def test_food_product_filters(self):
        food = self.env['product.template'].create({'name': 'Yoghurt', 'fp_is_food': True})
        ingredient = self.env['product.template'].create({'name': 'Milk', 'fp_is_food': True, 'fp_is_ingredient': True})
        other = self.env['product.template'].create({'name': 'Pallet', 'fp_is_food': False})
        action = self.env.ref('fp_base.fp_product_action')
        found = self.env['product.template'].with_user(self.qc_user).search([('fp_is_food', '=', True)])
        self.assertIn(food, found)
        self.assertIn(ingredient, found)
        self.assertNotIn(other, found)
        self.assertIn("'default_fp_is_food': True", action.context)
        ingredients = self.env['product.template'].search([('fp_is_ingredient', '=', True)])
        self.assertIn(ingredient, ingredients)
        self.assertNotIn(food, ingredients)

    def test_product_form_food_pages(self):
        nutrient = self.env['fp.nutrient'].create({'name': 'Protein', 'code': 'PROT_T', 'unit': 'g'})
        form = Form(self.env['product.template'])
        form.name = 'Cheddar'
        form.fp_is_food = True
        with form.fp_nutrient_ids.new() as line:
            line.nutrient_id = nutrient
            line.value = 25.0
        form.fp_specification = '<p>Aged 12 months</p>'
        product = form.save()
        self.assertEqual(product.fp_nutrient_ids.value, 25.0)
        self.assertEqual(product.fp_nutrient_ids.nutrient_unit, 'g')
        self.assertIn('Aged 12 months', product.fp_specification)
