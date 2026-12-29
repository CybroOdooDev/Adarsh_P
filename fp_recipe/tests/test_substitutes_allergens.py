# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo.exceptions import UserError
from odoo.tests import Form, tagged

from .common import FpRecipeCommon


@tagged('post_install', '-at_install')
class TestSubstitutesAndAllergens(FpRecipeCommon):

    def test_01_eu_allergen_rollup_and_regulatory_filter(self):
        """Scenario 2: Nut-containing ingredient in EU company rolls up Tree nuts as Contains."""
        self.company.fp_regulatory_profile_id = self.env.ref('fp_base.profile_eu')
        # Add buckwheat (Japan-only allergen) + may_contain sesame to sugar
        sesame = self.env.ref('fp_base.allergen_sesame')
        self.sugar.product_tmpl_id.write({
            'fp_allergen_ids': [(4, self.allergen_buckwheat.id)],
            'fp_may_contain_allergen_ids': [(4, sesame.id)],
        })
        _recipe, v1 = self._create_basic_recipe_version()
        v1.with_user(self.qa_user).action_approve('EU roll-up check')

        # EU 14 includes gluten, tree_nut, sesame, NOT buckwheat
        self.assertEqual(set(v1.allergen_ids.ids), {self.allergen_gluten.id, self.allergen_tree_nut.id})
        self.assertEqual(set(v1.may_contain_allergen_ids.ids), {sesame.id})
        self.assertEqual(set(self.finished_product.product_tmpl_id.fp_allergen_ids.ids), {self.allergen_gluten.id, self.allergen_tree_nut.id})
        self.assertEqual(set(self.finished_product.product_tmpl_id.fp_may_contain_allergen_ids.ids), {sesame.id})

    def test_01b_live_allergen_preview_matches_saved_rollup(self):
        """Declarations are visible on the form before saving and match the saved roll-up after save."""
        self.sugar.product_tmpl_id.write({'fp_allergen_ids': [(4, self.allergen_gluten.id)]})
        _recipe, v1 = self._create_basic_recipe_version()
        preview = {(aid, decl) for decl, aid, _products in v1._allergen_preview_rows()}
        self.assertIn((self.allergen_gluten.id, 'contains'), preview)
        saved = {(r.allergen_id.id, r.declaration_type) for r in v1.allergen_line_ids}
        self.assertEqual(preview, saved)

    def test_01b2_form_onchange_and_recompute_allergens(self):
        """Adding an ingredient in the form updates allergen_preview_html on change and via recompute button."""
        self.env.ref('base.group_user').implied_ids += self.env.ref('fp_recipe.group_fp_recipe_allergen')  # as in Settings
        _recipe, v1 = self._create_basic_recipe_version()
        with Form(v1) as form:
            self.assertNotIn(self.butter.display_name, form.allergen_preview_html or '')
            with form.line_ids.new() as line:
                line.product_id = self.butter
                line.quantity = 5.0
            self.assertIn(self.butter.display_name, form.allergen_preview_html)
            self.assertIn(self.allergen_milk.display_name, form.allergen_preview_html)
        v1.action_compute_allergens()
        self.assertIn(self.allergen_milk, v1.allergen_ids)
        self.assertIn(self.butter.display_name, v1.allergen_preview_html)

    def test_01c_substitute_for_material_added_in_same_save(self):
        """A substitute can name a material added on the same form save; it links to that recipe line."""
        _recipe, v1 = self._create_basic_recipe_version()
        self.assertNotIn(self.butter, v1.ingredient_product_ids)
        v1.with_user(self.rnd_user).write({
            'line_ids': [(0, 0, {
                'line_type': 'ingredient', 'product_id': self.butter.id,
                'quantity': 10.0, 'uom_id': self.kg_uom.id,
            })],
            'substitute_ids': [(0, 0, {
                'original_product_id': self.butter.id,
                'substitute_product_id': self.sugar.id,
                'ratio': 1.0,
                'uom_id': self.kg_uom.id,
            })],
        })
        sub = v1.substitute_ids.filtered(lambda s: s.original_product_id == self.butter)
        self.assertEqual(len(sub), 1)
        self.assertEqual(sub.line_id.product_id, self.butter)
        self.assertEqual(sub.version_id, v1)

    def test_01d_substitute_diff_follows_ingredient_allergen_change(self):
        """Changing an ingredient's allergens updates the substitute comparison at once."""
        _recipe, v1 = self._create_basic_recipe_version()
        line = self.env['fp.recipe.line'].create({
            'version_id': v1.id, 'line_type': 'ingredient', 'product_id': self.butter.id,
            'quantity': 10.0, 'uom_id': self.kg_uom.id,
        })
        sub = self.env['fp.recipe.substitute'].create({
            'line_id': line.id, 'version_id': v1.id,
            'original_product_id': self.butter.id, 'substitute_product_id': self.sugar.id,
            'ratio': 1.0,
        })
        self.butter.product_tmpl_id.write({'fp_allergen_ids': [(4, self.allergen_gluten.id)]})
        self.assertIn(self.allergen_gluten, sub.removed_allergen_ids)
        self.assertTrue(sub.allergen_change)
        self.butter.product_tmpl_id.write({'fp_allergen_ids': [(3, self.allergen_gluten.id)]})
        self.assertNotIn(self.allergen_gluten, sub.removed_allergen_ids)

    def test_01e_substitute_from_original_sets_line_and_removed_allergens(self):
        """Selecting the original ingredient in the form shows the allergen changes, and links its line on save."""
        _recipe, v1 = self._create_basic_recipe_version()
        butter_line = self.env['fp.recipe.line'].create({
            'version_id': v1.id, 'line_type': 'ingredient', 'product_id': self.butter.id,
            'quantity': 10.0, 'uom_id': self.kg_uom.id,
        })
        self.sugar.product_tmpl_id.write({'fp_allergen_ids': [(4, self.allergen_gluten.id)]})
        with Form(self.env['fp.recipe.substitute'], view='fp_recipe.fp_recipe_substitute_view_form') as form:
            form.version_id = v1
            form.original_product_id = self.butter
            form.substitute_product_id = self.sugar
            self.assertIn(self.allergen_milk, form.removed_allergen_ids)
            self.assertIn(self.allergen_gluten, form.added_allergen_ids)
            sub = form.save()
        self.assertEqual(sub.line_id, butter_line)
        self.assertIn(self.allergen_milk, sub.removed_allergen_ids)
        self.assertIn(self.allergen_gluten, sub.added_allergen_ids)

    def test_01f_new_ingredient_available_in_substitute_form_onchange(self):
        """Adding an ingredient line makes it immediately available in substitute original_product_id before save."""
        self.env.ref('base.group_user').implied_ids += self.env.ref('fp_recipe.group_fp_recipe_substitute')  # as in Settings
        _recipe, v1 = self._create_basic_recipe_version()
        with Form(v1) as form:
            with form.line_ids.new() as line:
                line.product_id = self.butter
                line.quantity = 5.0
            self.assertIn(self.butter.id, form.ingredient_product_ids.ids)
            with form.substitute_ids.new() as sub:
                sub.original_product_id = self.butter
                sub.substitute_product_id = self.sugar
                self.assertIn(self.allergen_milk, sub.removed_allergen_ids)
        created_sub = v1.substitute_ids.filtered(lambda s: s.original_product_id == self.butter)
        self.assertEqual(len(created_sub), 1)
        self.assertEqual(created_sub.line_id.product_id, self.butter)

    def test_02_substitute_allergen_warning_and_gate(self):
        """Scenario 3: Substitute introducing milk warns, cannot be used before QA approval, blocks activation."""
        _recipe, v1 = self._create_basic_recipe_version()
        sugar_line = v1.line_ids.filtered(lambda l: l.product_id == self.sugar)
        sub = self.env['fp.recipe.substitute'].with_user(self.rnd_user).create({
            'line_id': sugar_line.id,
            'substitute_product_id': self.butter.id,
            'ratio': 1.2,
            'uom_id': self.kg_uom.id,
        })
        self.assertTrue(sub.allergen_change)
        self.assertIn(self.allergen_milk, sub.added_allergen_ids)
        self.assertIn('Milk', sub.allergen_warning)
        self.assertTrue(sub.open_allergen_warning)
        self.assertFalse(sub.can_use_on_order())

        v1.with_user(self.qa_user).action_approve('Approved formula, sub still pending')
        # Activation must be blocked while open allergen warning exists on substitute
        with self.assertRaises(UserError):
            v1.with_user(self.qa_user).action_activate('Cannot go live yet')

        # Production Manager cannot approve substitute; R&D Manager approves with reason
        with self.assertRaises(UserError):
            sub.with_user(self.pm_user).action_approve('PM cannot')
        sub.with_user(self.rnd_user).action_approve('Allergen label updated for butter sub')
        self.assertTrue(sub.can_use_on_order())
        self.assertFalse(v1.open_substitute_warning)

        v1.with_user(self.qa_user).action_activate('Allergen warning resolved')
        self.assertEqual(v1.state, 'active')

    def test_03_ingredient_allergen_change_raises_qa_review(self):
        """Changing an ingredient's allergens later does not alter approved versions; raises QA review task."""
        _recipe, v_draft = self._create_basic_recipe_version()
        _recipe2, v_approved = self._create_basic_recipe_version()
        v_approved.with_user(self.qa_user).action_approve('Approved before change')
        before_allergens = set(v_approved.allergen_ids.ids)

        # Later, sugar gains Milk allergen
        self.sugar.product_tmpl_id.write({'fp_allergen_ids': [(4, self.allergen_milk.id)]})

        # Draft version refreshes automatically; Approved version stays unchanged & flags QA review
        self.assertIn(self.allergen_milk, v_draft.allergen_ids)
        self.assertIn(self.allergen_milk.display_name, v_draft.allergen_preview_html or '')
        self.assertEqual(set(v_approved.allergen_ids.ids), before_allergens)
        self.assertTrue(v_approved.allergen_review_needed)
        self.assertTrue(v_approved.activity_ids.filtered(lambda a: a.user_id == self.qa_user))

    def test_04_allergen_changeover_and_cleaning_rules(self):
        """Allergen changeover evaluates allergen-free after allergen and explicit product rules."""
        Changeover = self.env['fp.allergen.changeover']
        allergen_free_product = self.env['product.product'].create({
            'name': 'Plain Sugar Syrup',
            'is_storable': True,
            'fp_is_food': True,
        })
        nut_product = self.env['product.product'].create({
            'name': 'Almond Paste',
            'is_storable': True,
            'fp_is_food': True,
            'fp_allergen_ids': [(6, 0, [self.allergen_tree_nut.id])],
        })
        dairy_product = self.env['product.product'].create({
            'name': 'Sweet Cream',
            'is_storable': True,
            'fp_is_food': True,
            'fp_allergen_ids': [(6, 0, [self.allergen_milk.id])],
        })

        # Allergen-free after allergen -> swab verification required
        res1 = Changeover.check_changeover(nut_product, allergen_free_product)
        self.assertTrue(res1['cleaning_verification_required'])
        self.assertEqual(res1['changeover_type'], 'allergen_free_after_allergen')
        self.assertEqual(res1['cleaning_level'], 'swab_verify')

        # Different allergen after allergen -> full wash + verification required
        res2 = Changeover.check_changeover(nut_product, dairy_product)
        self.assertTrue(res2['cleaning_verification_required'])
        self.assertEqual(res2['changeover_type'], 'allergen_after_allergen')

        # Allergen product after allergen-free -> no allergen changeover cleaning required
        res3 = Changeover.check_changeover(allergen_free_product, nut_product)
        self.assertFalse(res3['cleaning_verification_required'])

        # Explicit product-pair rule overrides default
        rule = Changeover.create({
            'from_product_id': allergen_free_product.product_tmpl_id.id,
            'to_product_id': nut_product.product_tmpl_id.id,
            'changeover_type': 'custom',
            'cleaning_level': 'standard',
            'cleaning_verification_required': True,
            'estimated_cleaning_minutes': 15.0,
            'cleaning_instructions': 'Sanitize nozzles',
        })
        res4 = Changeover.check_changeover(allergen_free_product, nut_product)
        self.assertEqual(res4['rule_id'], rule.id)
        self.assertTrue(res4['cleaning_verification_required'])
        self.assertEqual(res4['estimated_cleaning_minutes'], 15.0)

    def test_06_edit_ingredient_allergens_with_active_substitute(self):
        """Editing an ingredient's allergens while used in an Active version's substitute must not raise UserError."""
        _recipe, v1 = self._create_basic_recipe_version()
        sub = self.env['fp.recipe.substitute'].with_user(self.rnd_user).create({
            'version_id': v1.id,
            'original_product_id': self.sugar.id,
            'substitute_product_id': self.butter.id,
            'ratio': 1.0,
        })
        sub.with_user(self.qa_user).action_approve('Approve sub')
        v1.with_user(self.qa_user).action_approve('Approve v1')
        v1.with_user(self.qa_user).action_activate('Activate v1')
        self.sugar.product_tmpl_id.write({'fp_allergen_ids': [(4, self.env.ref('fp_base.allergen_lupin').id)]})
        self.assertTrue(v1.allergen_review_needed)
