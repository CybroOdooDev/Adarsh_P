# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo.exceptions import AccessError
from odoo.tests import Form, tagged

from .common import FpSafetyCommon


@tagged('post_install', '-at_install')
class TestSafetyMenusSecurity(FpSafetyCommon):

    def test_menus_sit_under_food_processing_app(self):
        plans = self.env.ref('fp_safety.menu_fp_haccp_plans')
        self.assertEqual(plans.parent_id, self.env.ref('fp_base.menu_fp_sec_food_safety'))
        self.assertEqual(plans.action.res_model, 'fp.haccp.plan')
        for xmlid, model in (('menu_fp_hazards', 'fp.hazard'), ('menu_fp_ccps', 'fp.ccp')):
            menu = self.env.ref('fp_safety.%s' % xmlid)
            self.assertEqual(menu.parent_id, self.env.ref('fp_base.menu_fp_cfg_quality'))
            self.assertEqual(menu.action.res_model, model)
        for xmlid, model in (('menu_fp_ccp_logs', 'fp.ccp.log'),):
            menu = self.env.ref('fp_safety.%s' % xmlid)
            self.assertEqual(menu.parent_id, self.env.ref('fp_base.menu_fp_sec_food_safety'))
            self.assertEqual(menu.action.res_model, model)
        root = self.env.ref('fp_base.menu_fp_root')
        self.assertEqual(plans.parent_id.parent_id.parent_id, root)

    def test_no_second_app_and_base_menus_unchanged(self):
        apps = self.env['ir.ui.menu'].search([('parent_id', '=', False), ('name', '=', 'Food Safety')])
        self.assertFalse(apps)
        root = self.env.ref('fp_base.menu_fp_root')
        top = self.env['ir.ui.menu'].search([('parent_id', '=', root.id)], order='sequence, id')
        # the menus of the other modules of the suite may stand in between
        other = {'Procurement', 'Recipes', 'Production', 'Farmers and Collection', 'Workforce and Planning'}
        self.assertEqual([name for name in top.mapped('name') if name not in other], [
            'Operations', 'Products', 'Quality Control', 'Non-Conformances and CAPA', 'Safety Control', 'Reporting', 'Configuration'])

    def test_menus_visible_to_safety_user(self):
        visible = self.env['ir.ui.menu'].with_user(self.safety_user)._visible_menu_ids()
        for xmlid in ('menu_fp_haccp_plans', 'menu_fp_ccp_logs'):
            self.assertIn(self.env.ref('fp_safety.%s' % xmlid).id, visible)

    def test_feature_switch_hides_menu(self):
        self.assertTrue(self.safety_user.has_group('fp_safety.group_fp_safety_haccp'))
        settings = self.env['res.config.settings'].create({'group_fp_safety_haccp': False})
        settings.execute()
        self.safety_user.invalidate_recordset()
        self.assertFalse(self.safety_user.has_group('fp_safety.group_fp_safety_haccp'))
        visible = self.env['ir.ui.menu'].with_user(self.safety_user)._visible_menu_ids()
        self.assertNotIn(self.env.ref('fp_safety.menu_fp_haccp_plans').id, visible)

    def test_user_reads_masters_but_cannot_write(self):
        hazards = self.env['fp.hazard'].with_user(self.qc_user)
        self.assertTrue(hazards.search([]))
        with self.assertRaises(AccessError):
            hazards.create({'name': 'x', 'code': 'x_haz'})
        with self.assertRaises(AccessError):
            self.env['fp.ccp'].with_user(self.qc_user).search([]).write({'name': 'x'})

    def test_plan_form_creates_plan(self):
        form = Form(self.env['fp.haccp.plan'].with_user(self.safety_user))
        form.name = 'Form plan'
        plan = form.save()
        self.assertEqual(plan.state, 'draft')
        with self.assertRaises(AssertionError):  # steps are added only with the dialog
            Form(plan.with_user(self.safety_user)).step_ids.new()
        action = plan.action_add_step()
        step_form = Form(self.env['fp.haccp.step'].with_user(self.safety_user).with_context(**action['context']),
                         view='fp_safety.fp_haccp_step_view_form')
        step_form.name = 'Receiving'
        step_form.save()
        self.assertEqual(plan.step_ids.name, 'Receiving')

    def test_step_dialog_takes_hazards_and_ccps(self):
        plan = self.env['fp.haccp.plan'].with_user(self.safety_user).create({'name': 'Dialog plan'})
        action = plan.action_add_step()
        form = Form(self.env['fp.haccp.step'].with_user(self.safety_user).with_context(**action['context']),
                    view='fp_safety.fp_haccp_step_view_form')
        self.ccp.hazard_ids = self.hazard
        form.name = 'Cooking'
        with form.hazard_line_ids.new() as line:
            line.hazard_id = self.hazard
            line.severity = '5'
            line.likelihood = '4'
        with form.plan_ccp_ids.new() as plan_ccp:
            plan_ccp.ccp_id = self.ccp
        step = form.save()
        self.assertEqual(step.plan_id, plan)
        self.assertEqual(step.hazard_count, 1)
        self.assertEqual(step.ccp_count, 1)
        self.assertEqual(plan.plan_ccp_ids.hazard_line_ids, step.hazard_line_ids)

    def test_ccp_form_shows_company_unit(self):
        self.company.fp_temperature_unit = 'f'
        form = Form(self.ccp)
        self.assertAlmostEqual(form.min_limit_display, 167.0, places=6)
        form.min_limit_display = 176.0
        form.save()
        self.assertAlmostEqual(self.ccp.min_limit, 80.0, places=6)

    def test_step_dialog_ccp_autofills_hazards(self):
        plan = self.env['fp.haccp.plan'].with_user(self.safety_user).create({'name': 'Autofill dialog plan'})
        action = plan.action_add_step()
        self.ccp.hazard_ids = self.hazard
        form = Form(self.env['fp.haccp.step'].with_user(self.safety_user).with_context(**action['context']),
                    view='fp_safety.fp_haccp_step_view_form')
        form.name = 'Cooking'
        with form.plan_ccp_ids.new() as plan_ccp:
            plan_ccp.ccp_id = self.ccp
        self.assertEqual(len(form.hazard_line_ids), 1)
        step = form.save()
        self.assertEqual(step.hazard_line_ids.hazard_id, self.hazard)
        self.assertEqual(step.plan_ccp_ids.hazard_line_ids, step.hazard_line_ids)
