# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo.exceptions import UserError, ValidationError
from odoo.tests import tagged

from .common import FpRecipeCommon


@tagged('post_install', '-at_install')
class TestBomAndMrpIntegration(FpRecipeCommon):

    def test_01_bom_generation_sync_and_manual_edit_overwrite(self):
        """BoM generated on Active with ingredients, packaging, stages; manual edits overwritten & logged."""
        _recipe, v1 = self._create_basic_recipe_version(batch_size=500.0, target_yield=100.0)
        self.env['fp.recipe.line'].with_user(self.rnd_user).create({
            'version_id': v1.id,
            'line_type': 'packaging',
            'product_id': self.box.id,
            'quantity': 50.0,
            'uom_id': self.unit_uom.id,
        })
        sugar_line = v1.line_ids.filtered(lambda l: l.product_id == self.sugar)
        sub = self.env['fp.recipe.substitute'].with_user(self.rnd_user).create({
            'line_id': sugar_line.id,
            'substitute_product_id': self.butter.id,
            'ratio': 1.0,
            'uom_id': self.kg_uom.id,
        })
        sub.with_user(self.qa_user).action_approve('Approved sub')

        v1.with_user(self.qa_user).action_approve('Approve with packaging')
        v1.with_user(self.qa_user).action_activate('Activate and generate BoM')

        bom = v1.bom_id
        self.assertTrue(bom)
        self.assertEqual(bom.fp_recipe_version_id, v1)
        self.assertEqual(bom.product_qty, 500.0)
        # 3 ingredients + 1 packaging = 4 BoM lines (substitutes NOT extra BoM lines!)
        self.assertEqual(len(bom.bom_line_ids), 4)
        self.assertEqual(len(bom.operation_ids), 2)
        bom_sugar_line = bom.bom_line_ids.filtered(lambda l: l.product_id == self.sugar)
        self.assertEqual(bom_sugar_line.fp_allowed_substitute_ids, sub)

        # Manual edit on BoM flags fp_manually_edited; next sync overwrites & logs
        bom_sugar_line.sudo().write({'product_qty': 999.0})
        self.assertTrue(bom.fp_manually_edited)
        v1.with_user(self.pm_user).action_sync_bom()
        self.assertFalse(bom.fp_manually_edited)
        re_synced = bom.bom_line_ids.filtered(lambda l: l.product_id == self.sugar)
        self.assertEqual(re_synced.product_qty, 150.0)
        self.assertTrue(self.env['fp.audit.log'].sudo().search([
            ('res_model', '=', 'mrp.bom'), ('res_id', '=', bom.id),
        ]))

    def test_02_activate_v2_running_order_keeps_old_bom_and_substitution(self):
        """Scenario 4: Activate v2 -> v1 Obsolete, BoM updated, running MO keeps old components & v1."""
        _recipe, v1 = self._create_basic_recipe_version(batch_size=500.0, target_yield=100.0)
        sugar_line = v1.line_ids.filtered(lambda l: l.product_id == self.sugar)
        sub_pending = self.env['fp.recipe.substitute'].with_user(self.rnd_user).create({
            'line_id': sugar_line.id,
            'substitute_product_id': self.flour.id,  # wait: pick butter as milk-containing sub, approve later
            'ratio': 1.5,
        })
        # Wait: let's keep a separate approved & unapproved sub test on MO
        sub_pending.with_user(self.rnd_user).write({'substitute_product_id': self.butter.id})
        sub_pending.with_user(self.qa_user).action_approve('Approved for MO test')

        v1.with_user(self.qa_user).action_approve('Approve v1')
        v1.with_user(self.qa_user).action_activate('Activate v1')

        mo_running = self.env['mrp.production'].create({
            'product_id': self.finished_product.id,
            'product_qty': 500.0,
            'product_uom_id': self.kg_uom.id,
            'bom_id': v1.bom_id.id,
        })
        mo_running.action_confirm()
        self.assertEqual(mo_running.fp_recipe_version_id, v1)
        old_sugar_qty = mo_running.move_raw_ids.filtered(lambda m: m.product_id == self.sugar).product_uom_qty
        self.assertEqual(old_sugar_qty, 150.0)

        # Create & activate v2 with sugar changed to 200 kg
        action = v1.with_user(self.rnd_user).action_new_version()
        v2 = self.env['fp.recipe.version'].browse(action['res_id'])
        v2.line_ids.filtered(lambda l: l.product_id == self.sugar).with_user(self.rnd_user).write({'quantity': 200.0})
        v2.with_user(self.qa_user).action_approve('Approve v2')
        v2.substitute_ids.with_user(self.qa_user).action_approve('Approve v2 sub')
        v2.with_user(self.qa_user).action_activate('Activate v2')

        self.assertEqual(v1.state, 'obsolete')
        self.assertEqual(v2.bom_id.bom_line_ids.filtered(lambda l: l.product_id == self.sugar).product_qty, 200.0)
        # Running MO still keeps v1 and 150 kg sugar
        self.assertEqual(mo_running.fp_recipe_version_id, v1)
        self.assertEqual(mo_running.move_raw_ids.filtered(lambda m: m.product_id == self.sugar).product_uom_qty, 150.0)

        # New MO uses v2 and 200 kg sugar
        mo_new = self.env['mrp.production'].create({
            'product_id': self.finished_product.id,
            'product_qty': 500.0,
            'product_uom_id': self.kg_uom.id,
            'bom_id': v2.bom_id.id,
        })
        mo_new.action_confirm()
        self.assertEqual(mo_new.fp_recipe_version_id, v2)
        self.assertEqual(mo_new.move_raw_ids.filtered(lambda m: m.product_id == self.sugar).product_uom_qty, 200.0)

        # Cannot create a new MO directly pointing to Obsolete v1
        with self.assertRaises(ValidationError):
            self.env['mrp.production'].create({
                'product_id': self.finished_product.id,
                'product_qty': 100.0,
                'product_uom_id': self.kg_uom.id,
                'fp_recipe_version_id': v1.id,
            })

        # Deleting v1 used on an MO is blocked
        with self.assertRaises(UserError):
            v1.with_user(self.qa_user).unlink()

        # Apply approved substitute on mo_running (150 kg sugar * 1.5 = 225 kg butter)
        sugar_move = mo_running.move_raw_ids.filtered(lambda m: m.product_id == self.sugar)
        mo_running.action_apply_substitute(sugar_move, sub_pending)
        self.assertEqual(sugar_move.product_id, self.butter)
        self.assertEqual(sugar_move.product_uom_qty, 225.0)

    def test_03_trial_mo_and_batch_record_section_provider(self):
        """Trial MO uses R&D Trial version & holds output lot; batch record section provider returns recipe data."""
        _recipe, v1 = self._create_basic_recipe_version(batch_size=100.0, target_yield=100.0)
        v1.with_user(self.rnd_user).action_move_to_trial()

        mo_trial = self.env['mrp.production'].create({
            'product_id': self.finished_product.id,
            'product_qty': 100.0,
            'product_uom_id': self.kg_uom.id,
            'fp_recipe_version_id': v1.id,
        })
        self.assertTrue(mo_trial.fp_is_trial)
        mo_trial.action_confirm()
        self.assertEqual(len(mo_trial.move_raw_ids), 3)

        # Batch record section provider returns Recipe & Formulation section
        sections = self.env['fp.section.provider'].get_sections(mo_trial)
        recipe_sections = [s for s in sections if s['module'] == 'fp_recipe']
        self.assertEqual(len(recipe_sections), 1)
        labels = {line['label']: line['value'] for line in recipe_sections[0]['lines']}
        self.assertIn('v1 (trial)', labels['Version'])
        self.assertIn('Tree nuts', labels['Allergens (Contains)'])

    def test_04_views_render_and_trial_lot_hold(self):
        """Inherited and custom views render cleanly; trial MO output lot is held as non-saleable."""
        for model_name in (
            'fp.recipe', 'fp.recipe.version', 'fp.recipe.substitute',
            'fp.recipe.allergen', 'fp.allergen.changeover',
            'mrp.bom', 'mrp.production', 'product.template', 'res.config.settings',
        ):
            view_types = ['list', 'form'] if model_name not in ('fp.recipe.allergen', 'res.config.settings') else (
                ['list'] if model_name == 'fp.recipe.allergen' else ['form']
            )
            for vtype in view_types:
                self.env[model_name].get_view(view_type=vtype)

        # Completing a trial MO places produced lot on hold (non-saleable)
        _recipe, v1 = self._create_basic_recipe_version(batch_size=10.0, target_yield=100.0)
        v1.with_user(self.rnd_user).action_move_to_trial()
        trial_lot = self.env['stock.lot'].create({
            'name': 'TRIAL-LOT-01',
            'product_id': self.finished_product.id,
            'company_id': self.company.id,
        })
        mo_trial = self.env['mrp.production'].create({
            'product_id': self.finished_product.id,
            'product_qty': 10.0,
            'product_uom_id': self.kg_uom.id,
            'fp_is_trial': True,
            'fp_recipe_version_id': v1.id,
            'lot_producing_ids': [(4, trial_lot.id)],
            'qty_producing': 10.0,
        })
        mo_trial.action_confirm()
        mo_trial.set_qty_producing()
        mo_trial.move_raw_ids.picked = True
        mo_trial.with_context(skip_consumption=True).button_mark_done()
        self.assertEqual(mo_trial.state, 'done')
        self.assertEqual(trial_lot.fp_status, 'trial')
        self.assertEqual(trial_lot.fp_qa_state, 'trial')
        with self.assertRaises(UserError):
            trial_lot.action_fp_release(reason='Cannot sell trial')
