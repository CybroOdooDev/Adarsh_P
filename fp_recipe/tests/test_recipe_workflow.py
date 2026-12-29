# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import Form, tagged

from .common import FpRecipeCommon


@tagged('post_install', '-at_install')
class TestRecipeWorkflow(FpRecipeCommon):

    def test_01_approve_without_role_or_reason_refused(self):
        """Scenario 1: R&D Manager approves and activates version; PM is refused; reason is required."""
        _recipe, v1 = self._create_basic_recipe_version()
        v1.with_user(self.rnd_user).action_move_to_trial()
        self.assertEqual(v1.state, 'trial')

        # Production Manager cannot approve
        with self.assertRaises(UserError):
            v1.with_user(self.pm_user).action_approve('PM tried')
        # R&D Manager without reason is refused
        with self.assertRaises(UserError):
            v1.with_user(self.rnd_user).action_approve('')

        # R&D Manager with reason succeeds and writes audit log
        v1.with_user(self.rnd_user).action_approve('Lab trial passed')
        self.assertEqual(v1.state, 'qa_approved')
        self.assertEqual(v1.approved_by, self.rnd_user)
        self.assertEqual(v1.approval_reason, 'Lab trial passed')

        # Production Manager cannot activate; R&D/QA Manager without reason refused
        with self.assertRaises(UserError):
            v1.with_user(self.pm_user).action_activate('Activate')
        with self.assertRaises(UserError):
            v1.with_user(self.rnd_user).action_activate('')

        v1.with_user(self.rnd_user).action_activate('Release to production')
        self.assertEqual(v1.state, 'active')
        logs = self.env['fp.audit.log'].sudo().search([
            ('res_model', '=', 'fp.recipe.version'),
            ('res_id', '=', v1.id),
            ('kind', '=', 'transition'),
        ])
        self.assertIn('Release to production', logs.mapped('reason'))

    def test_01b_approve_and_activate_without_reason_popup(self):
        """Direct button calls (reason=None) approve and activate cleanly while recording audit reasons."""
        recipe, v1 = self._create_basic_recipe_version()
        v1.with_user(self.qa_user).action_approve()
        self.assertEqual(v1.state, 'qa_approved')
        self.assertEqual(v1.approved_by, self.qa_user)
        self.assertTrue(v1.approval_reason)

        v1.with_user(self.qa_user).action_activate()
        self.assertEqual(v1.state, 'active')
        self.assertEqual(v1.activated_by, self.qa_user)
        self.assertEqual(recipe.active_version_id, v1)
        logs = self.env['fp.audit.log'].sudo().search([
            ('res_model', '=', 'fp.recipe.version'),
            ('res_id', '=', v1.id),
            ('kind', '=', 'transition'),
        ])
        self.assertTrue(all(logs.mapped('reason')))

    def test_02_immutability_and_new_version(self):
        """Scenario 6: Editing QA Approved or Active version is refused with pointer to New Version."""
        recipe, v1 = self._create_basic_recipe_version()
        v1.with_user(self.qa_user).action_approve('Approved')
        with self.assertRaises(UserError):
            v1.with_user(self.rnd_user).write({'batch_size': 600.0})
        with self.assertRaises(UserError):
            v1.line_ids[0].with_user(self.rnd_user).write({'quantity': 310.0})

        v1.with_user(self.qa_user).action_activate('Go live')
        with self.assertRaises(UserError):
            v1.with_user(self.qa_user).write({'instructions': '<p>Changed</p>'})
        with self.assertRaises(UserError):
            v1.with_user(self.qa_user).unlink()

        # Planner cannot edit even Draft
        action = v1.with_user(self.rnd_user).action_new_version()
        v2 = self.env['fp.recipe.version'].browse(action['res_id'])
        self.assertEqual(v2.version_number, 2)
        self.assertEqual(v2.state, 'draft')
        self.assertEqual(v2.parent_version_id, v1)
        self.assertEqual(len(v2.line_ids), 3)
        self.assertEqual(len(v2.stage_ids), 2)
        with self.assertRaises(AccessError):
            v2.with_user(self.planner_user).write({'batch_size': 700.0})

        # Activating v2 makes v1 Obsolete automatically
        v2.with_user(self.qa_user).action_approve('V2 approved')
        v2.with_user(self.qa_user).action_activate('V2 live')
        self.assertEqual(v2.state, 'active')
        self.assertEqual(v1.state, 'obsolete')
        self.assertEqual(recipe.active_version_id, v2)

    def test_03_ingredient_flag_and_percentage_tolerance(self):
        """Ingredients require fp_is_ingredient; percentage recipes must total 100% within tolerance."""
        recipe = self.env['fp.recipe'].with_user(self.rnd_user).create({
            'name': 'Percentage Mix',
            'product_tmpl_id': self.finished_product.product_tmpl_id.id,
        })
        # Non-ingredient product cannot be added as ingredient line
        with self.assertRaises(ValidationError):
            self.env['fp.recipe.version'].with_user(self.rnd_user).create({
                'recipe_id': recipe.id,
                'formulation_mode': 'percentage',
                'batch_size': 100.0,
                'line_ids': [
                    (0, 0, {'line_type': 'ingredient', 'product_id': self.box.id, 'percentage': 100.0}),
                ],
            })

        self.company.fp_recipe_percentage_tolerance = 0.5
        v_pct = self.env['fp.recipe.version'].with_user(self.rnd_user).create({
            'recipe_id': recipe.id,
            'formulation_mode': 'percentage',
            'batch_size': 200.0,
            'uom_id': self.kg_uom.id,
            'line_ids': [
                (0, 0, {'line_type': 'ingredient', 'product_id': self.flour.id, 'percentage': 70.0}),
                (0, 0, {'line_type': 'ingredient', 'product_id': self.sugar.id, 'percentage': 25.0}),
                (0, 0, {'line_type': 'packaging', 'product_id': self.box.id, 'quantity': 20.0, 'uom_id': self.unit_uom.id}),
            ],
        })
        self.assertTrue(v_pct.percentage_warning)
        self.assertAlmostEqual(v_pct.line_ids.filtered(lambda l: l.product_id == self.flour).quantity, 140.0)
        with self.assertRaises(ValidationError):
            v_pct.with_user(self.qa_user).action_approve('Bad total')

        # Adjust sugar to 29.8% (total 99.8%, within 0.5% tolerance)
        sugar_line = v_pct.line_ids.filtered(lambda l: l.product_id == self.sugar)
        sugar_line.with_user(self.rnd_user).write({'percentage': 29.8})
        self.assertFalse(v_pct.percentage_warning)
        v_pct.with_user(self.qa_user).action_approve('Within tolerance')
        self.assertEqual(v_pct.state, 'qa_approved')

    def test_03b_trial_result_is_rnd_only_and_approval_is_qa_only(self):
        """Mark Trial Passed / Fail Trial / Approve belong to R&D (not Production User)."""
        _recipe, v1 = self._create_basic_recipe_version()
        v1.with_user(self.rnd_user).action_move_to_trial()
        with self.assertRaises(UserError):
            v1.with_user(self.pm_user).action_record_trial_pass()
        with self.assertRaises(UserError):
            v1.with_user(self.pm_user).action_fail_trial('Not mine to fail')
        v1.with_user(self.rnd_user).action_record_trial_pass()
        self.assertEqual(v1.trial_result, 'passed')
        with self.assertRaises(UserError):
            v1.with_user(self.pm_user).action_approve('PM cannot approve')
        v1.with_user(self.rnd_user).action_approve('R&D approved')
        self.assertEqual(v1.state, 'qa_approved')

    def test_04_single_active_per_product_per_plant_and_trial_fail(self):
        """Only one Active version per product per plant; failed trial creates new Draft version."""
        plant_a = self.env['stock.warehouse'].create({'name': 'Plant A', 'code': 'FPA'})
        plant_b = self.env['stock.warehouse'].create({'name': 'Plant B', 'code': 'FPB'})

        _r1, v1_a = self._create_basic_recipe_version(plant=plant_a)
        _r2, v1_a2 = self._create_basic_recipe_version(plant=plant_a)
        _r3, v1_b = self._create_basic_recipe_version(plant=plant_b)

        v1_a.with_user(self.qa_user).action_approve('OK')
        v1_a.with_user(self.qa_user).action_activate('Live A1')
        v1_b.with_user(self.qa_user).action_approve('OK')
        v1_b.with_user(self.qa_user).action_activate('Live B1')
        self.assertEqual(v1_a.state, 'active')
        self.assertEqual(v1_b.state, 'active')

        # Second recipe for same product in Plant A supersedes the first
        v1_a2.with_user(self.qa_user).action_approve('OK 2')
        v1_a2.with_user(self.qa_user).action_activate('Live A2')
        self.assertEqual(v1_a2.state, 'active')
        self.assertEqual(v1_a.state, 'obsolete')
        self.assertEqual(v1_b.state, 'active')

        # Trial failure creates new Draft and obsoletes failed trial
        v1_a2.with_user(self.rnd_user).action_new_version()
        v_trial = v1_a2.recipe_id.version_ids.filtered(lambda v: v.state == 'draft')
        v_trial.with_user(self.rnd_user).action_move_to_trial()
        v_trial.with_user(self.rnd_user).write({'trial_actual_yield_pct': 72.0, 'trial_deviations': 'Too dry'})
        res = v_trial.with_user(self.rnd_user).action_fail_trial('Too dry, increase moisture')
        self.assertEqual(v_trial.state, 'obsolete')
        self.assertEqual(v_trial.trial_result, 'failed')
        self.assertTrue(res)
        self.assertFalse(self.env['fp.recipe.version'].search([('parent_version_id', '=', v_trial.id)]))

    def test_05_plant_isolation_and_stage_unit_conversion(self):
        """Plant record rules hide other plants; stage parameters convert via fp.unit."""
        plant_a = self.env['stock.warehouse'].create({'name': 'North Plant', 'code': 'NPL'})
        plant_b = self.env['stock.warehouse'].create({'name': 'South Plant', 'code': 'SPL'})
        r_a, v_a = self._create_basic_recipe_version(plant=plant_a)
        r_b, _v_b = self._create_basic_recipe_version(plant=plant_b)

        self.rnd_user.write({'fp_all_plants': False, 'fp_plant_ids': [(6, 0, plant_a.ids)]})
        visible = self.env['fp.recipe'].with_user(self.rnd_user).search([('id', 'in', (r_a | r_b).ids)])
        self.assertEqual(visible, r_a)

        # Stage parameter stores base unit (Celsius) and displays Fahrenheit when configured
        self.company.fp_temperature_unit = 'f'
        cooking_stage = v_a.stage_ids.filtered(lambda s: s.name == 'Cooking')
        temp_param = cooking_stage.fp_stage_parameter_ids.filtered(lambda p: p.quantity_kind == 'temperature')[:1]
        self.assertTrue(temp_param)
        temp_param.with_user(self.rnd_user).write({'display_target_value': 212.0})
        self.assertAlmostEqual(temp_param.target_value, 100.0, places=2)
        self.assertEqual(temp_param.unit_label, '\N{DEGREE SIGN}F')

    def test_06_recipe_creation_with_initial_version_context(self):
        """Task 1: Creating fp.recipe with fp_create_initial_version creates v1 in Draft with parameters."""
        recipe = self.env['fp.recipe'].with_user(self.rnd_user).with_context(
            fp_create_initial_version=True,
        ).create({
            'product_tmpl_id': self.finished_product.product_tmpl_id.id,
            'initial_formulation_mode': 'percentage',
            'initial_batch_size': 250.0,
            'initial_target_yield_pct': 92.0,
            'initial_instructions': '<p>Initial step</p>',
        })
        self.assertEqual(len(recipe.version_ids), 1)
        v1 = recipe.version_ids
        self.assertEqual(v1.version_number, 1)
        self.assertEqual(v1.state, 'draft')
        self.assertEqual(v1.formulation_mode, 'percentage')
        self.assertEqual(v1.batch_size, 250.0)
        self.assertEqual(v1.target_yield_pct, 92.0)
        self.assertEqual(recipe.draft_version_id, v1)

    def test_07_recipe_allergens_from_product_and_active_version_sync(self):
        """Contains/May Contain update from product on selection, and active_version_id recomputes on state changes."""
        prod = self.env['product.product'].create({
            'name': 'Sesame Biscuit',
            'is_storable': True,
            'fp_is_food': True,
            'fp_allergen_ids': [(6, 0, [self.allergen_gluten.id])],
            'fp_may_contain_allergen_ids': [(6, 0, [self.env.ref('fp_base.allergen_sesame').id])],
        })
        recipe = self.env['fp.recipe'].with_user(self.rnd_user).create({
            'product_tmpl_id': prod.product_tmpl_id.id,
        })
        self.assertEqual(recipe.allergen_ids, self.allergen_gluten)
        self.assertEqual(recipe.may_contain_allergen_ids, self.env.ref('fp_base.allergen_sesame'))
        self.assertFalse(recipe.active_version_id)

        v1 = self.env['fp.recipe.version'].with_user(self.rnd_user).create({
            'recipe_id': recipe.id,
            'batch_size': 100.0,
            'uom_id': self.kg_uom.id,
            'line_ids': [
                (0, 0, {'line_type': 'ingredient', 'product_id': self.almond.id, 'quantity': 100.0, 'uom_id': self.kg_uom.id}),
            ],
        })
        v1.with_user(self.qa_user).action_approve('Approve')
        v1.with_user(self.qa_user).action_activate('Activate')
        self.assertEqual(recipe.active_version_id, v1)
        self.assertEqual(recipe.allergen_ids, self.allergen_tree_nut)

        v1.with_user(self.qa_user).action_set_obsolete('Retire')
        self.assertFalse(recipe.active_version_id)

    def test_08_additional_recipe_groups_and_access(self):
        """fp_recipe has R&D User (creates/edits recipes, cannot approve) and R&D Manager (approves)."""
        rnd_user = self.env['res.users'].create({
            'name': 'R&D User', 'login': 'fp_rnd_user_test', 'email': 'rnd_user@example.com',
            'group_ids': [(6, 0, [self.env.ref('fp_recipe.group_fp_rnd_user').id])],
        })
        rnd_mgr = self.env['res.users'].create({
            'name': 'R&D Manager', 'login': 'fp_rnd_mgr_test', 'email': 'rnd_mgr@example.com',
            'group_ids': [(6, 0, [self.env.ref('fp_recipe.group_fp_rnd_manager').id])],
        })
        qa_mgr = self.env['res.users'].create({
            'name': 'QA Manager Role', 'login': 'fp_qa_role_test', 'email': 'qa_role@example.com',
            'group_ids': [(6, 0, [self.env.ref('fp_base.group_fp_qa_manager').id])],
        })
        prod_mgr = self.env['res.users'].create({
            'name': 'Prod Manager Role', 'login': 'fp_prod_role_test', 'email': 'prod_role@example.com',
            'group_ids': [(6, 0, [
                self.env.ref('fp_base.group_fp_user').id,
                self.env.ref('mrp.group_mrp_manager').id,
            ])],
        })
        fp_mgr = self.env['res.users'].create({
            'name': 'FP Manager', 'login': 'fp_rec_admin_test', 'email': 'rec_admin@example.com',
            'group_ids': [(6, 0, [self.env.ref('fp_base.group_fp_manager').id])],
        })

        self.assertTrue(rnd_mgr.has_group('fp_recipe.group_fp_rnd_user'))
        self.assertTrue(fp_mgr.has_group('fp_recipe.group_fp_rnd_manager'))
        self.assertTrue(
            self.env.ref('fp_recipe.group_fp_rnd_manager')
            in self.env.ref('fp_base.group_fp_manager').all_implied_ids
        )

        # R&D User can create recipe + draft version & add lines, but cannot R&D-approve; R&D Manager approves
        user_recipe = self.env['fp.recipe'].with_user(rnd_user).create({
            'name': 'R&D User Formula',
            'product_tmpl_id': self.finished_product.product_tmpl_id.id,
        })
        user_v1 = self.env['fp.recipe.version'].with_user(rnd_user).create({
            'recipe_id': user_recipe.id,
            'uom_id': self.kg_uom.id,
            'batch_size': 100.0,
            'line_ids': [(0, 0, {
                'line_type': 'ingredient', 'product_id': self.sugar.id,
                'quantity': 100.0, 'uom_id': self.kg_uom.id,
            })],
        })
        with self.assertRaises(UserError):
            user_v1.with_user(rnd_user).action_approve('R&D User cannot approve')
        user_v1.with_user(rnd_mgr).action_approve('R&D Manager approved')
        self.assertEqual(user_v1.state, 'qa_approved')

        # Production Manager cannot approve; R&D Manager can approve and delete Draft versions
        recipe, v1 = self._create_basic_recipe_version()
        with self.assertRaises(UserError):
            v1.with_user(prod_mgr).action_approve('Production Manager cannot approve')
        v1.with_user(rnd_mgr).action_approve('R&D Manager approved')
        self.assertEqual(v1.state, 'qa_approved')
        recipe2, v2 = self._create_basic_recipe_version()
        v2.with_user(rnd_mgr).unlink()
        self.assertFalse(v2.exists())

        # QA Manager can manage allergens & read recipes
        allergen = self.env['fp.allergen'].with_user(qa_mgr).create({
            'name': 'Lupin Test', 'code': 'LUP_TEST',
        })
        self.assertTrue(allergen.exists())
        self.env['fp.recipe'].with_user(qa_mgr).search([('id', '=', recipe.id)])

        # Production Manager has read access on recipes, not recipe write access
        self.env['fp.recipe'].with_user(prod_mgr).search([('id', '=', recipe.id)])
        with self.assertRaises(AccessError):
            recipe.with_user(prod_mgr).write({'name': 'No write'})

    def test_09_auto_version_number_and_clone_from_existing(self):
        """Creating a new version for a recipe auto-increments version_number and New Draft Version clones existing lines."""
        recipe, v1 = self._create_basic_recipe_version()
        v1.with_user(self.qa_user).action_approve('Approve v1')
        v1.with_user(self.qa_user).action_activate('Activate v1')

        # Creating with default version_number=1 auto-generates v2 instead of hitting unique constraint
        v2 = self.env['fp.recipe.version'].with_user(self.rnd_user).create({
            'recipe_id': recipe.id,
            'version_number': 1,
        })
        self.assertEqual(v2.version_number, 2)

        # New Draft Version on recipe clones from Active v1 and increments to v3
        action = recipe.with_user(self.rnd_user).action_create_draft_version()
        v3 = self.env['fp.recipe.version'].browse(action['res_id'])
        self.assertEqual(v3.version_number, 3)
        self.assertEqual(v3.parent_version_id, v1)
        self.assertEqual(len(v3.line_ids), len(v1.line_ids))

    def test_10_set_draft_and_quantity_onchange_keeps_manual_batch_size(self):
        """Setting an approved version back to Draft and editing quantity updates total_ingredient_qty while preserving manual batch_size."""
        _recipe, v1 = self._create_basic_recipe_version()
        v1.with_user(self.rnd_user).action_approve('Approve v1')
        v1.with_user(self.rnd_user).action_set_draft()
        self.assertEqual(v1.state, 'draft')

        expected_total = sum(v1.line_ids.filtered(lambda l: l.line_type == 'ingredient')[1:].mapped('quantity')) + 120.0
        with Form(v1) as form:
            with form.line_ids.edit(0) as line:
                line.quantity = 120.0
            self.assertAlmostEqual(form.total_ingredient_qty, expected_total)
            self.assertAlmostEqual(form.batch_size, 500.0)
            self.assertAlmostEqual(form.expected_output_qty, 500.0)

    def test_quantity_is_one_when_an_ingredient_is_chosen(self):
        _recipe, version = self._create_basic_recipe_version()
        version.line_ids = False
        with Form(version) as form:
            with form.line_ids.new() as line:
                line.product_id = self.flour
                self.assertEqual(line.quantity, 1)
                line.quantity = 7
                line.product_id = self.sugar
                self.assertEqual(line.quantity, 7, "a typed quantity is kept")
        version.line_ids = False
        version.formulation_mode = 'percentage'
        with Form(version) as form:
            with form.line_ids.new() as line:
                line.product_id = self.flour
                self.assertEqual((line.quantity, line.percentage), (0, 0))
                line.percentage = 100
                self.assertEqual(line.quantity, version.batch_size)

    def test_stages_are_operations_of_the_version_bom(self):
        """A version's stages are the operations of its own bill of materials: archived while the version is
        being developed, copied by New Version, locked once approved, and the only active one after activation."""
        _recipe, v1 = self._create_basic_recipe_version()
        bom1 = v1.bom_id
        self.assertTrue(bom1)
        self.assertFalse(bom1.active, "a draft version's bill of materials is archived")
        self.assertEqual(bom1.fp_recipe_version_id, v1)
        self.assertEqual(v1.stage_ids.bom_id, bom1)
        self.assertEqual(v1.stage_ids.sorted('sequence').mapped('name'), ['Mixing', 'Cooking'])
        cooking = v1.stage_ids.filtered(lambda s: s.name == 'Cooking')
        self.assertEqual(len(cooking.fp_stage_parameter_ids), 3)
        self.assertTrue(cooking.workcenter_id, "a stage added without a line gets one")
        v1.line_ids[:1].with_user(self.rnd_user).operation_id = cooking

        v1.with_user(self.rnd_user).action_move_to_trial()
        v1.with_user(self.qa_user).action_approve('ok')
        with self.assertRaises(UserError):
            cooking.with_user(self.rnd_user).write({'fp_target_yield_pct': 90.0})
        with self.assertRaises(UserError):
            cooking.fp_stage_parameter_ids[:1].with_user(self.rnd_user).write({'max_value': 5.0})
        v1.with_user(self.qa_user).action_activate('go')
        self.assertTrue(bom1.active)
        self.assertEqual(bom1.bom_line_ids.filtered('operation_id').operation_id, cooking)

        action = v1.with_user(self.rnd_user).action_new_version()
        v2 = self.env['fp.recipe.version'].browse(action['res_id'])
        self.assertNotEqual(v2.bom_id, bom1)
        self.assertEqual(v2.stage_ids.mapped('name'), v1.stage_ids.mapped('name'))
        self.assertEqual(v2.stage_ids.bom_id, v2.bom_id)
        self.assertEqual(v2.line_ids.filtered('operation_id').operation_id.name, 'Cooking')
        self.assertEqual(v2.line_ids.filtered('operation_id').operation_id.fp_recipe_version_id, v2)
        v2_cooking = v2.stage_ids.filtered(lambda s: s.name == 'Cooking')
        v2_cooking.with_user(self.rnd_user).write({'fp_target_yield_pct': 90.0})
        self.assertEqual(cooking.fp_target_yield_pct, 100.0, "the old version keeps its own stages")

        v2.with_user(self.qa_user).action_approve('ok')
        v2.with_user(self.qa_user).action_activate('go')
        self.assertTrue(v2.bom_id.active)
        self.assertFalse(bom1.active, "the superseded version's bill of materials is archived")
        self.assertEqual(v1.stage_ids.mapped('name'), ['Mixing', 'Cooking'], "archived stages stay on the version")
        data = v1.get_comparison_data(v2)
        self.assertTrue(data['stages_changed'])
