# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo.tests import TransactionCase


class FpRecipeCommon(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.company.fp_regulatory_profile_id = cls.env.ref('fp_base.profile_eu')
        cls.kg_uom = cls.env.ref('uom.product_uom_kgm')
        cls.unit_uom = cls.env.ref('uom.product_uom_unit')

        cls.rnd_user = cls.env['res.users'].create({
            'name': 'R&D Manager', 'login': 'fp_rnd_test', 'email': 'rnd@example.com',
            'group_ids': [(6, 0, [cls.env.ref('fp_recipe.group_fp_rnd_manager').id])],
        })
        cls.qa_user = cls.env['res.users'].create({
            'name': 'QA Manager', 'login': 'fp_qa_test', 'email': 'qa_recipe@example.com',
            'group_ids': [(6, 0, [cls.env.ref('fp_base.group_fp_qa_manager').id])],
        })
        cls.pm_user = cls.env['res.users'].create({
            'name': 'Prod Manager', 'login': 'fp_pm_test', 'email': 'pm_recipe@example.com',
            'group_ids': [(6, 0, [
                cls.env.ref('fp_base.group_fp_user').id,
                cls.env.ref('mrp.group_mrp_manager').id,
            ])],
        })
        cls.planner_user = cls.env['res.users'].create({
            'name': 'Planner', 'login': 'fp_planner_test', 'email': 'planner@example.com',
            'group_ids': [(6, 0, [cls.env.ref('fp_base.group_fp_user').id])],
        })

        cls.allergen_gluten = cls.env.ref('fp_base.allergen_gluten')
        cls.allergen_milk = cls.env.ref('fp_base.allergen_milk')
        cls.allergen_tree_nut = cls.env.ref('fp_base.allergen_tree_nut')
        cls.allergen_buckwheat = cls.env.ref('fp_base.allergen_buckwheat')

        cls.finished_product = cls.env['product.product'].create({
            'name': 'Nutty Biscuit',
            'is_storable': True,
            'tracking': 'lot',
            'uom_id': cls.kg_uom.id,
            'fp_is_food': True,
        })
        cls.flour = cls.env['product.product'].create({
            'name': 'Wheat Flour',
            'is_storable': True,
            'uom_id': cls.kg_uom.id,
            'fp_is_food': True,
            'fp_is_ingredient': True,
            'fp_allergen_ids': [(6, 0, [cls.allergen_gluten.id])],
        })
        cls.almond = cls.env['product.product'].create({
            'name': 'Crushed Almonds',
            'is_storable': True,
            'uom_id': cls.kg_uom.id,
            'fp_is_food': True,
            'fp_is_ingredient': True,
            'fp_allergen_ids': [(6, 0, [cls.allergen_tree_nut.id])],
        })
        cls.sugar = cls.env['product.product'].create({
            'name': 'Cane Sugar',
            'is_storable': True,
            'uom_id': cls.kg_uom.id,
            'fp_is_food': True,
            'fp_is_ingredient': True,
        })
        cls.butter = cls.env['product.product'].create({
            'name': 'Dairy Butter',
            'is_storable': True,
            'uom_id': cls.kg_uom.id,
            'fp_is_food': True,
            'fp_is_ingredient': True,
            'fp_allergen_ids': [(6, 0, [cls.allergen_milk.id])],
        })
        cls.box = cls.env['product.product'].create({
            'name': 'Cardboard Box',
            'is_storable': True,
            'uom_id': cls.unit_uom.id,
            'fp_is_food': False,
            'fp_is_ingredient': False,
        })

    def _create_basic_recipe_version(self, product=None, plant=None, batch_size=500.0, target_yield=100.0):
        product = product or self.finished_product
        recipe = self.env['fp.recipe'].with_user(self.rnd_user).create({
            'name': f'{product.name} Recipe',
            'product_tmpl_id': product.product_tmpl_id.id,
            'plant_id': plant.id if plant else False,
        })
        version = self.env['fp.recipe.version'].with_user(self.rnd_user).create({
            'recipe_id': recipe.id,
            'batch_size': batch_size,
            'uom_id': self.kg_uom.id,
            'target_yield_pct': target_yield,
            'instructions': '<p>Mix and bake thoroughly.</p>',
            'line_ids': [
                (0, 0, {'line_type': 'ingredient', 'product_id': self.flour.id, 'quantity': 300.0, 'uom_id': self.kg_uom.id}),
                (0, 0, {'line_type': 'ingredient', 'product_id': self.sugar.id, 'quantity': 150.0, 'uom_id': self.kg_uom.id}),
                (0, 0, {'line_type': 'ingredient', 'product_id': self.almond.id, 'quantity': 50.0, 'uom_id': self.kg_uom.id}),
            ],
            'stage_ids': [
                (0, 0, {'name': 'Mixing', 'sequence': 10, 'time_cycle_manual': 20.0, 'fp_stage_parameter_ids': [
                    (0, 0, {'parameter_id': self.env.ref('fp_base.qc_temperature').id})]}),
                (0, 0, {'name': 'Cooking', 'sequence': 20, 'time_cycle_manual': 40.0, 'fp_stage_parameter_ids': [
                    (0, 0, {'parameter_id': self.env.ref(f'fp_base.{code}').id})
                    for code in ('qc_temperature', 'qc_ph', 'qc_brix')]}),
            ],
        })
        return recipe, version
