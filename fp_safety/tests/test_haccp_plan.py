# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from .common import FpSafetyCommon


@tagged('post_install', '-at_install')
class TestHaccpPlan(FpSafetyCommon):

    def test_reference_and_defaults(self):
        plan = self._make_plan()
        self.assertTrue(plan.reference.startswith('HACCP/'))
        self.assertEqual(plan.state, 'draft')
        self.assertEqual(plan.step_count, 1)

    def test_risk_score_and_significance(self):
        plan = self._make_plan()
        line = plan.step_ids.hazard_line_ids
        self.assertEqual(line.risk_score, 20)
        self.assertTrue(line.significant)
        line.write({'severity': '1', 'likelihood': '2'})
        self.assertFalse(line.significant)
        plan.significance_threshold = 2
        self.assertTrue(line.significant)

    def test_hazards_entered_from_the_plan(self):
        plan = self._make_plan()
        step = plan.step_ids
        hazard = self.env.ref('fp_safety.hazard_listeria')
        plan.write({'hazard_line_ids': [(0, 0, {
            'step_id': step.id, 'hazard_id': hazard.id, 'severity': '5', 'likelihood': '4'})]})
        new_line = plan.hazard_line_ids.filtered(lambda line: line.hazard_id == hazard)
        self.assertEqual(new_line.step_id, step)
        self.assertEqual(new_line.plan_id, plan)
        self.assertTrue(new_line.significant)
        self.assertIn(new_line, step.hazard_line_ids)

    def test_hazard_line_has_readable_name(self):
        plan = self._make_plan()
        line = plan.step_ids.hazard_line_ids
        self.assertEqual(line.display_name, "%s - %s" % (plan.step_ids.name, self.hazard.name))

    def test_add_step_dialog_action(self):
        plan = self._make_plan()
        action = plan.action_add_step()
        self.assertEqual((action['res_model'], action['target']), ('fp.haccp.step', 'new'))
        self.assertEqual(action['context']['default_plan_id'], plan.id)
        step = self.env['fp.haccp.step'].with_context(**action['context']).create({
            'name': 'Cooling',
            'hazard_line_ids': [(0, 0, {'hazard_id': self.hazard.id, 'severity': '4', 'likelihood': '3'})],
        })
        self.assertEqual(step.plan_id, plan)
        self.assertEqual(len(step.hazard_line_ids), 1)
        plan.action_activate  # exists
        self.assertEqual(plan.step_count, 2)

    def test_plan_ccp_copies_master_and_numbers(self):
        plan = self._make_plan()
        ccp = self._add_ccp(plan)
        self.assertEqual(ccp.number, 1)
        self.assertEqual(ccp.name, 'CCP 1: Cooking core temperature')
        self.assertEqual((ccp.limit_type, ccp.min_limit), ('min', 75.0))
        self.assertEqual(ccp.parameter_id, self.temperature)
        self.assertEqual(ccp.monitoring_method, self.ccp.monitoring_method)
        second = self._add_ccp(plan, ccp_id=self.env.ref('fp_safety.ccp_hot_holding').id)
        self.assertEqual(second.number, 2)

    def test_plan_ccp_limit_can_differ_from_master(self):
        plan = self._make_plan()
        ccp = self._add_ccp(plan)
        ccp.min_limit = 82.0
        self.assertEqual(self.ccp.min_limit, 75.0)
        self.assertTrue(ccp.fp_limit_ok(82.0))
        self.assertFalse(ccp.fp_limit_ok(80.0))

    def test_ccp_hazard_must_belong_to_its_step(self):
        plan = self._make_plan(step_ids=[
            (0, 0, {'name': 'Cooking', 'hazard_line_ids': [(0, 0, {'hazard_id': self.hazard.id})]}),
            (0, 0, {'name': 'Chilling', 'hazard_line_ids': [(0, 0, {'hazard_id': self.hazard.id})]}),
        ])
        first, second = plan.step_ids
        with self.assertRaises(UserError):
            self._add_ccp(plan, step_id=first.id, hazard_line_ids=[(6, 0, second.hazard_line_ids.ids)])

    def test_activate_needs_steps(self):
        plan = self.env['fp.haccp.plan'].create({'name': 'Empty'})
        with self.assertRaises(UserError):
            plan.action_activate()

    def test_activate_needs_control_for_significant_hazard(self):
        plan = self._make_plan()
        plan.step_ids.hazard_line_ids.control_measure = False
        with self.assertRaises(UserError):
            plan.action_activate()
        self._add_ccp(plan)
        plan.action_activate()
        self.assertEqual(plan.state, 'active')
        self.assertEqual(plan.activated_by, self.env.user)

    def test_activate_with_control_measure_only(self):
        plan = self._make_plan()
        plan.step_ids.hazard_line_ids.control_measure = 'Prerequisite programme'
        plan.action_activate()
        self.assertEqual(plan.state, 'active')

    def test_ccp_without_hazard_blocks_activation(self):
        self.ccp.hazard_ids = False
        plan = self._make_plan(step_ids=[(0, 0, {'name': 'Receiving'})])
        self._add_ccp(plan)
        self.assertFalse(plan.plan_ccp_ids.hazard_line_ids)
        with self.assertRaises(UserError):
            plan.action_activate()

    def test_active_plan_is_locked(self):
        plan = self._make_plan()
        self._add_ccp(plan)
        plan.action_activate()
        with self.assertRaises(UserError):
            plan.step_ids.name = 'Changed'
        with self.assertRaises(UserError):
            plan.step_ids.hazard_line_ids.severity = '1'
        with self.assertRaises(UserError):
            plan.plan_ccp_ids.min_limit = 10.0
        with self.assertRaises(UserError):
            plan.write({'step_ids': [(0, 0, {'name': 'New step'})]})
        with self.assertRaises(UserError):
            plan.unlink()

    def test_set_draft_reopens_editing(self):
        plan = self._make_plan()
        self._add_ccp(plan)
        plan.action_activate()
        plan.action_set_draft()
        plan.step_ids.name = 'Changed'
        self.assertEqual(plan.step_ids.name, 'Changed')
        self.assertFalse(plan.activated_by)

    def test_retire(self):
        plan = self._make_plan()
        self._add_ccp(plan)
        plan.action_activate()
        plan.action_retire()
        self.assertEqual(plan.state, 'retired')

    def test_same_product_cannot_have_two_active_plans_on_same_scope(self):
        first = self._make_plan()
        self._add_ccp(first)
        first.action_activate()
        second = self._make_plan(name='Second')
        self._add_ccp(second)
        with self.assertRaises(UserError):
            second.action_activate()
        plant = self.env['stock.warehouse'].search([('company_id', '=', second.company_id.id)], limit=1)
        (first | second).plant_id = plant
        with self.assertRaises(UserError):
            second.action_activate()
        second.line_id = self._make_line('Line 2', plant=plant)
        second.action_activate()
        self.assertEqual(second.state, 'active')

    def test_state_transitions_are_audited(self):
        plan = self._make_plan()
        self._add_ccp(plan)
        plan.action_activate()
        log = self.env['fp.audit.log'].search([
            ('res_model', '=', 'fp.haccp.plan'), ('res_id', '=', plan.id), ('field_name', '=', 'state')])
        self.assertTrue(log)

    def test_copy_plan(self):
        plan = self._make_plan()
        self._add_ccp(plan)
        plan.action_activate()
        copy = plan.copy()
        self.assertEqual(copy.state, 'draft')
        self.assertNotEqual(copy.reference, plan.reference)
        self.assertEqual(len(copy.step_ids), 1)
        self.assertEqual(len(copy.step_ids.hazard_line_ids), 1)

    def test_only_food_safety_roles_activate(self):
        plan = self._make_plan()
        self._add_ccp(plan)
        with self.assertRaises(UserError):
            plan.with_user(self.qc_user).sudo(False).action_activate()
        plan.with_user(self.safety_user).action_activate()
        self.assertEqual(plan.state, 'active')

    def test_plain_user_cannot_create_plan(self):
        with self.assertRaises(AccessError):
            self.env['fp.haccp.plan'].with_user(self.qc_user).create({'name': 'Nope'})

    def test_new_revision_copies_and_replaces(self):
        plan = self._make_plan()
        self._add_ccp(plan)
        plan.action_activate()
        self.assertEqual(plan.version, 1)
        rev = self.env['fp.haccp.plan'].browse(plan.action_new_revision()['res_id'])
        self.assertEqual((rev.state, rev.version, rev.reference), ('draft', 2, plan.reference))
        number = plan.reference.rsplit('/', 1)[1]
        self.assertEqual(plan.full_reference, 'HACCP/V1/%s' % number)
        self.assertEqual(rev.full_reference, 'HACCP/V2/%s' % number)
        self.assertEqual(rev.previous_plan_id, plan)
        self.assertEqual(rev.step_count, 1)
        self.assertEqual(rev.ccp_count, 1)
        self.assertEqual(rev.plan_ccp_ids.hazard_line_ids, rev.step_ids.hazard_line_ids)
        self.assertNotEqual(rev.step_ids, plan.step_ids)
        self.assertEqual(plan.revision_count, 2)
        with self.assertRaises(UserError):  # newer version exists
            plan.action_new_revision()
        with self.assertRaises(UserError):  # reason missing
            rev.action_activate()
        rev.revision_note = 'Raised cooking limit'
        rev.action_activate()
        self.assertEqual(rev.state, 'active')
        self.assertEqual(plan.state, 'retired')
        with self.assertRaises(UserError):  # superseded version stays retired
            plan.action_set_draft()

    def test_ccp_added_from_step_links_hazards(self):
        plan = self.env['fp.haccp.plan'].create({
            'name': 'Inline CCP plan',
            'step_ids': [(0, 0, {
                'name': 'Cooking',
                'hazard_line_ids': [(0, 0, {'hazard_id': self.hazard.id, 'severity': '5', 'likelihood': '4'})],
                'plan_ccp_ids': [(0, 0, {'ccp_id': self.ccp.id})],
            })],
        })
        ccp = plan.plan_ccp_ids
        self.assertEqual(ccp.step_id, plan.step_ids)
        self.assertEqual(ccp.hazard_line_ids, plan.step_ids.hazard_line_ids)

    def test_ccp_library_hazards_autofill_step(self):
        self.ccp.hazard_ids = self.hazard
        plan = self.env['fp.haccp.plan'].create({
            'name': 'Autofill plan',
            'step_ids': [(0, 0, {'name': 'Cooking', 'plan_ccp_ids': [(0, 0, {'ccp_id': self.ccp.id})]})],
        })
        line = plan.step_ids.hazard_line_ids
        self.assertEqual(line.hazard_id, self.hazard)
        self.assertEqual(plan.plan_ccp_ids.hazard_line_ids, line)
