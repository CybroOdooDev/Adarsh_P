# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from unittest.mock import patch

from odoo.exceptions import AccessError, UserError
from odoo.tests import Form, tagged

from .common import FpSafetyCommon


@tagged('post_install', '-at_install')
class TestCcpLog(FpSafetyCommon):

    def setUp(self):
        super().setUp()
        self.plan = self._make_plan()
        self._add_ccp(self.plan)
        self.plan.action_activate()
        self.plan_ccp = self.plan.plan_ccp_ids

    def _reading(self, value, **extra):
        values = {'plan_ccp_id': self.plan_ccp.id, 'value': value}
        values.update(extra)
        return self.env['fp.ccp.log'].create(values)

    def test_reading_within_limit_passes_without_hold(self):
        log = self._reading(80.0, lot_id=self.lot.id)
        self.assertEqual(log.result, 'pass')
        self.assertTrue(log.name.startswith('CCPL/'))
        self.assertFalse(log.hold_id)
        self.assertEqual(self.lot.fp_open_hold_count, 0)

    def test_form_judges_the_reading_before_save(self):
        with Form(self.env['fp.ccp.log']) as form:
            form.plan_ccp_id = self.plan_ccp
            form.value_display = 80.0
            self.assertEqual(form.result, 'pass')
            self.assertFalse(form.deviation_reason)
            form.value_display = 70.0
            self.assertEqual(form.result, 'fail')
            self.assertIn('below the minimum', form.deviation_reason)

    def test_changing_product_clears_a_lot_of_another_product(self):
        other = self.env['product.template'].create({'name': 'Cooked beef', 'fp_is_food': True})
        with Form(self.env['fp.ccp.log']) as form:
            form.plan_ccp_id = self.plan_ccp
            form.lot_id = self.lot
            form.product_tmpl_id = other
            self.assertFalse(form.lot_id)

    def test_limit_boundary_passes(self):
        self.assertEqual(self._reading(75.0).result, 'pass')
        self.assertEqual(self._reading(74.99).result, 'fail')

    def test_deviation_reason_shown_only_on_deviation(self):
        self.assertFalse(self._reading(80.0).deviation_reason)
        self.assertIn('below the minimum', self._reading(70.0).deviation_reason)

    def test_deviation_holds_lot_and_opens_ncr(self):
        log = self._reading(70.0, lot_id=self.lot.id)
        self.assertEqual(log.result, 'fail')
        self.assertTrue(log.hold_id)
        self.assertEqual(log.hold_id.lot_id, self.lot)
        self.assertEqual(log.hold_id.reason_id.code, 'ccp_deviation')
        self.assertEqual(log.hold_id.source_module, 'fp_safety')
        self.assertEqual(self.lot.fp_status, 'on_hold')
        ncr = log.ncr_id
        self.assertTrue(ncr)
        self.assertEqual(ncr, log.hold_id.ncr_id)
        self.assertEqual(ncr.source, 'fp_safety')
        self.assertEqual((ncr.source_model, ncr.source_res_id), ('fp.ccp.log', log.id))
        self.assertIn('outside the critical limit', ncr.description)
        self.assertIn('70.00', ncr.description)

    def test_deviation_opens_the_capa_of_the_ccp(self):
        log = self._reading(70.0, lot_id=self.lot.id)
        capa = log.ncr_id.capa_ids
        self.assertEqual(len(capa), 1)
        self.assertEqual(capa.state, 'new')
        self.assertEqual(capa.corrective_action, log.plan_ccp_id.corrective_action)
        self.assertEqual(log.ncr_id.state, 'review')

    def test_ncr_closes_only_after_its_capa_is_closed(self):
        ncr = self._reading(70.0, lot_id=self.lot.id).ncr_id
        with self.assertRaises(UserError):
            ncr.action_close(reason='Resolved', hold_decision='release')
        capa = ncr.capa_ids
        capa.write({'corrective_action': 'Burner replaced', 'effectiveness_check': 'Re-measured 78 C'})
        capa.with_user(self.qa_user).action_close()
        ncr.with_user(self.qa_user).action_close(reason='Resolved', hold_decision='release')
        self.assertEqual(ncr.state, 'closed')

    def test_deviation_without_lot_holds_the_reading(self):
        log = self._reading(60.0)
        self.assertTrue(log.hold_id)
        self.assertFalse(log.hold_id.lot_id)
        self.assertEqual((log.hold_id.target_model, log.hold_id.target_res_id), ('fp.ccp.log', log.id))
        self.assertTrue(log.ncr_id)

    def test_deviation_sends_alert(self):
        with patch.object(type(self.env['fp.alert']), 'notify', autospec=True) as notify:
            log = self._reading(60.0)
        events = [call.args[1] for call in notify.call_args_list]
        self.assertIn('ccp_deviation', events)
        self.assertEqual(log.result, 'fail')

    def test_operator_enters_reading_and_deviation_still_raised(self):
        log = self.env['fp.ccp.log'].with_user(self.qc_user).create({
            'plan_ccp_id': self.plan_ccp.id, 'value': 50.0, 'lot_id': self.lot.id})
        self.assertEqual(log.operator_id, self.qc_user)
        self.assertTrue(log.hold_id)
        self.assertEqual(self.lot.fp_status, 'on_hold')

    def test_entry_in_company_unit(self):
        self.company.fp_temperature_unit = 'f'
        log = self.env['fp.ccp.log'].create({'plan_ccp_id': self.plan_ccp.id, 'value_display': 167.0})
        self.assertAlmostEqual(log.value, 75.0, places=6)
        self.assertEqual(log.result, 'pass')
        low = self.env['fp.ccp.log'].create({'plan_ccp_id': self.plan_ccp.id, 'value_display': 150.0})
        self.assertAlmostEqual(low.value, 65.5555556, places=5)
        self.assertEqual(low.result, 'fail')
        self.assertEqual(low.limit_unit_label, "\N{DEGREE SIGN}F")

    def test_gate_blocks_reading_on_inactive_plan(self):
        draft = self._make_plan(name='Draft plan', product_tmpl_ids=[(5, 0, 0)])
        draft_ccp = self._add_ccp(draft)
        with self.assertRaises(UserError) as caught:
            self.env['fp.ccp.log'].create({'plan_ccp_id': draft_ccp.id, 'value': 80.0})
        self.assertIn('is not active', str(caught.exception))
        self.assertEqual(self.env['fp.gate'].check('ccp_entry')['passed'], True)

    def test_gate_rule_registered_for_ccp_entry(self):
        draft = self._make_plan(name='Draft plan', product_tmpl_ids=[(5, 0, 0)])
        draft_ccp = self._add_ccp(draft)
        log = self.env['fp.ccp.log'].new({'plan_ccp_id': draft_ccp.id})
        result = self.env['fp.gate'].check('ccp_entry', log)
        self.assertFalse(result['passed'])
        self.assertEqual([failure['rule'] for failure in result['failures']], ['ccp_plan_inactive'])

    def test_manager_override_of_gate_is_logged(self):
        self.plan.action_retire()
        with self.assertRaises(UserError):
            self.env['fp.ccp.log'].create({'plan_ccp_id': self.plan_ccp.id, 'value': 80.0})
        log = self.env['fp.ccp.log'].with_user(self.qa_user).with_context(
            fp_override_reason='Plan retired by mistake').create({'plan_ccp_id': self.plan_ccp.id, 'value': 80.0})
        self.assertTrue(log)
        self.assertTrue(self.env['fp.override'].search([('event', '=', 'ccp_entry')]))
        with self.assertRaises(UserError):
            self.env['fp.ccp.log'].with_user(self.qc_user).with_context(
                fp_override_reason='Please').create({'plan_ccp_id': self.plan_ccp.id, 'value': 80.0})

    def test_reading_is_immutable(self):
        log = self._reading(80.0)
        for vals in ({'value': 90.0}, {'plan_ccp_id': False}, {'lot_id': self.lot.id}, {'min_limit': 1.0},
                     {'value_display': 10.0}, {'reading_date': '2020-01-01 00:00:00'}):
            with self.assertRaises(UserError, msg=str(vals)):
                log.write(vals)
        log.note = 'Probe was calibrated'
        self.assertEqual(log.note, 'Probe was calibrated')

    def test_reading_cannot_be_deleted(self):
        log = self._reading(80.0)
        with self.assertRaises(UserError):
            log.unlink()

    def test_limit_of_the_time_is_kept(self):
        log = self._reading(80.0)
        self.plan.action_set_draft()
        self.plan_ccp.min_limit = 90.0
        self.assertEqual(log.min_limit, 75.0)
        self.assertEqual(log.result, 'pass')
        self.assertEqual(log.limit_text, "\N{GREATER-THAN OR EQUAL TO} 75.00 \N{DEGREE SIGN}C")

    def test_product_defaults_from_single_product_plan(self):
        self.assertEqual(self._reading(80.0).product_tmpl_id, self.food)

    def test_readings_audited_by_chatter_and_list_filters(self):
        ok = self._reading(80.0)
        bad = self._reading(10.0)
        found = self.env['fp.ccp.log'].search([('result', '=', 'fail'), ('plan_id', '=', self.plan.id)])
        self.assertEqual(found, bad)
        self.assertNotIn(ok, found)

    def test_plain_internal_user_cannot_read(self):
        outsider = self.env['res.users'].create({'name': 'Out', 'login': 'fp_out', 'email': 'o@example.com'})
        with self.assertRaises(AccessError):
            self.env['fp.ccp.log'].with_user(outsider).search([])

    def test_warning_when_line_not_ready(self):
        plant = self.env['stock.warehouse'].search([], limit=1)
        line = self._make_line('WL', plant=plant)
        sanitation = self.env['fp.sanitation.plan'].create({
            'name': 'WL cleaning', 'plant_id': plant.id, 'line_id': line.id})
        plan = self._make_plan(name='Line plan', plant_id=plant.id, line_id=line.id, product_tmpl_ids=[(5, 0, 0)])
        self._add_ccp(plan)
        plan.action_activate()
        with self.assertRaisesRegex(UserError, 'not ready for CCP monitoring'):
            self.env['fp.ccp.log'].create({'plan_ccp_id': plan.plan_ccp_ids.id, 'value': 80.0})
        onchange = self.env['fp.ccp.log'].onchange(
            {'plan_ccp_id': plan.plan_ccp_ids.id}, ['plan_ccp_id'], {'plan_ccp_id': {}})
        self.assertIn('Line not ready', str(onchange.get('warning')))
        cleaning = self.env['fp.sanitation.log'].create({'plan_id': sanitation.id})
        cleaning.line_ids.filtered('mandatory').write({'done': True})
        cleaning.action_done()
        cleaning.with_user(self.safety_user).action_verify()
        log = self.env['fp.ccp.log'].create({'plan_ccp_id': plan.plan_ccp_ids.id, 'value': 80.0})
        self.assertFalse(log.line_warning)
