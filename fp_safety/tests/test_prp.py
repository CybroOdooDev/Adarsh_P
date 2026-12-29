# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
import re

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import Form, tagged

from .common import FpSafetyCommon


@tagged('post_install', '-at_install')
class TestPrerequisiteRegisters(FpSafetyCommon):

    def setUp(self):
        super().setUp()
        self.plant = self.env['stock.warehouse'].search([], limit=1)

    def _pest(self, **extra):
        values = {'plant_id': self.plant.id, 'pest_type': 'rodent', 'activity': 'low', 'area': 'Dock 2'}
        values.update(extra)
        return self.env['fp.pest.record'].create(values)

    def _water(self, **extra):
        values = {'plant_id': self.plant.id}
        if 'point_id' not in extra:
            extra['point_id'] = self.env['fp.water.point'].create(
                {'name': 'Tap 3', 'plant_id': self.plant.id}).id
        if 'line_ids' not in extra:
            extra['line_ids'] = self._water_lines(**{'Free_chlorine': 0.5})
        values.update(extra)
        return self.env['fp.water.test'].create(values)

    def test_low_pest_activity_is_only_recorded(self):
        record = self._pest()
        self.assertTrue(record.name.startswith('PEST/'))
        self.assertFalse(record.ncr_id)

    def test_high_pest_activity_opens_ncr_and_action(self):
        record = self._pest(activity='high')
        self.assertTrue(record.ncr_id)
        self.assertEqual((record.ncr_id.source_model, record.ncr_id.source_res_id), ('fp.pest.record', record.id))
        self.assertEqual(len(record.ncr_id.capa_ids), 1)
        self.assertFalse(record.hold_id)

    def test_no_pest_with_activity_is_refused(self):
        with self.assertRaises(UserError):
            self._pest(pest_type='none', activity='low')

    def test_signed_entry_is_a_record(self):
        record = self._pest()
        record.action_sign()
        self.assertEqual((record.state, record.signed_by), ('signed', self.env.user))
        with self.assertRaises(UserError):
            record.activity = 'high'
        record.note = 'Contractor will return Friday'
        with self.assertRaises(UserError):
            record.unlink()

    def test_water_within_limit_passes(self):
        self.assertEqual(self._water().result_state, 'pass')
        self.assertEqual(self._water(line_ids=self._water_lines(Free_chlorine=0.2)).result_state, 'pass')
        self.assertEqual(self._water(line_ids=self._water_lines(Free_chlorine=1.0)).result_state, 'pass')

    def test_water_out_of_limit_waits_for_raise_ncr(self):
        test = self._water(line_ids=self._water_lines(Free_chlorine=1.8, pH=7.2))
        self.assertEqual(test.result_state, 'fail')
        self.assertFalse(test.ncr_id)
        test.action_raise_ncr()
        self.assertEqual(test.ncr_id.severity, 'critical')
        self.assertEqual(len(test.ncr_id.capa_ids), 1)
        self.assertEqual(test.capa_count, 1)
        self.assertEqual(test.action_view_ncr()['res_id'], test.ncr_id.id)
        self.assertEqual(test.action_view_capa()['res_id'], test.ncr_id.capa_ids.id)
        # a re-test of all the parameters, failed or not, is planned
        retest = test.retest_ids
        self.assertEqual(len(retest), 1)
        self.assertEqual((retest.state, retest.retest_of_id, retest.water_planned), ('draft', test, True))
        self.assertEqual(retest.point_id, test.point_id)
        self.assertEqual(sorted(retest.line_ids.parameter_id.mapped('name')), ['Free chlorine', 'pH'])
        self.assertEqual(retest.name, test.name + '/RE1')
        self.assertEqual(test.retest_count, 1)
        self.assertEqual(test.action_view_retests()['res_id'], retest.id)
        with self.assertRaises(UserError):
            test.action_raise_ncr()

    def test_hold_reason_holds_the_water_when_the_ncr_is_raised(self):
        reason = self.env.ref('fp_safety.hold_reason_water_out_of_limit')
        test = self._water(line_ids=self._water_lines(Free_chlorine=1.8), hold_reason_id=reason.id)
        test.action_raise_ncr()
        self.assertEqual((test.hold_id.reason_id, test.hold_id.state), (reason, 'open'))
        self.assertEqual(test.ncr_id.hold_id, test.hold_id)
        self.assertEqual(test.action_view_hold()['res_id'], test.hold_id.id)
        # the passing re-test releases the hold and closes the CAPA and the NCR
        retest = test.retest_ids
        retest.line_ids.result = 0.5
        retest.action_sign()
        self.assertEqual((test.hold_id.state, test.ncr_id.capa_ids.state, test.ncr_id.state),
                         ('closed', 'closed', 'closed'))

    def test_hold_reason_settings_decide_the_ncr_and_the_capa(self):
        reasons = self.env['fp.hold.reason']
        no_ncr = reasons.create({'name': 'Water note', 'code': 'water_note'})
        no_capa = reasons.create({'name': 'Water review', 'code': 'water_review', 'creates_ncr': True})
        test = self._water(line_ids=self._water_lines(Free_chlorine=1.8), hold_reason_id=no_ncr.id)
        self.assertFalse(test.ncr_enabled)
        with self.assertRaises(UserError):
            test.action_raise_ncr()  # no NCR here: the button is Create Re-test and Hold
        test.action_create_retest()
        self.assertEqual((test.hold_id.state, bool(test.ncr_id)), ('open', False))
        self.assertEqual(len(test.retest_ids), 1)
        self.assertEqual(test.retest_ids.hold_reason_id, no_ncr)
        with self.assertRaises(UserError):
            test.action_create_retest()
        # no NCR to close: the passing re-test releases the hold
        retest = test.retest_ids
        retest.line_ids.result = 0.5
        retest.action_sign()
        self.assertEqual(test.hold_id.state, 'closed')
        test = self._water(line_ids=self._water_lines(Free_chlorine=1.8), hold_reason_id=no_capa.id)
        self.assertTrue(test.ncr_enabled)
        with self.assertRaises(UserError):
            test.action_create_retest()  # an NCR is enabled: the button is Raise NCR
        test.action_raise_ncr()
        self.assertTrue(test.ncr_id)
        self.assertFalse(test.ncr_id.capa_ids)
        self.assertEqual(test.ncr_id.hold_id, test.hold_id)

    def test_a_capa_needs_an_ncr_on_the_hold_reason(self):
        with self.assertRaises(ValidationError):
            self.env['fp.hold.reason'].create({'name': 'Bad', 'code': 'bad_reason', 'creates_capa': True})

    def test_no_hold_reason_raises_no_hold(self):
        test = self._water(line_ids=self._water_lines(Free_chlorine=1.8), hold_reason_id=False)
        test.action_raise_ncr()
        self.assertFalse(test.hold_id)
        self.assertTrue(test.ncr_id.capa_ids)

    def test_water_test_takes_the_water_out_of_limit_reason(self):
        test = self._water()
        self.assertEqual(test.hold_reason_id.code, 'water_out_of_limit')

    def test_water_point_area_belongs_to_the_plant(self):
        area = self.env['fp.production.area'].create({'name': 'Filling', 'plant_id': self.plant.id})
        other = self.env['stock.warehouse'].create({'name': 'Other plant', 'code': 'OTH'})
        point = self.env['fp.water.point'].create({'name': 'Tap', 'plant_id': self.plant.id, 'area_id': area.id})
        self.assertEqual(point.area_id, area)
        with self.assertRaises(UserError):
            point.plant_id = other

    def test_failed_product_water_restricts_the_area_of_its_point(self):
        area = self.env['fp.production.area'].create({'name': 'Mixing', 'plant_id': self.plant.id})
        point = self.env['fp.water.point'].create({
            'name': 'Mixing tap', 'plant_id': self.plant.id, 'area_id': area.id})
        test = self._water(point_id=point.id, line_ids=self._water_lines(Free_chlorine=1.8))
        self.assertEqual(test.area_id, area)
        self.assertFalse(area._fp_hold_message())
        test.action_raise_ncr()
        self.assertTrue(point.on_hold)
        self.assertIn(area.display_name, area._fp_hold_message())
        self.assertIn(test.name, area._fp_hold_message())
        # the passing re-test releases the hold, and the area is free again
        retest = test.retest_ids
        retest.line_ids.result = 0.5
        retest.action_sign()
        self.assertFalse(point.on_hold)
        self.assertFalse(area._fp_hold_message())

    def test_failed_waste_water_does_not_restrict_the_area(self):
        area = self.env['fp.production.area'].create({'name': 'Effluent', 'plant_id': self.plant.id})
        point = self.env['fp.water.point'].create({
            'name': 'Drain', 'plant_id': self.plant.id, 'area_id': area.id, 'water_source': 'wastewater'})
        parameter = self._param('pH', 'wastewater')
        test = self._water(point_id=point.id, product_contact=False, line_ids=[
            (0, 0, {'parameter_id': parameter.id, 'result': 3})])
        test.action_raise_ncr()
        self.assertTrue(test.hold_id)
        self.assertFalse(area._fp_hold_message())

    def test_passing_retest_closes_the_capa_and_ncr(self):
        test = self._water(line_ids=self._water_lines(Free_chlorine=1.8))
        test.action_raise_ncr()
        ncr, capa, retest = test.ncr_id, test.ncr_id.capa_ids, test.retest_ids
        self.assertFalse(test.retest_passed)
        retest.line_ids.result = 0.5
        self.assertEqual(retest.result_state, 'pass')
        self.assertNotEqual(ncr.state, 'closed')
        self.assertFalse(test.retest_passed)
        retest.action_sign()
        self.assertTrue(test.retest_passed)
        self.assertEqual(capa.state, 'closed')
        self.assertEqual(ncr.state, 'closed')
        self.assertIn(retest.name, ncr.close_reason)
        self.assertIn(retest.name, capa.effectiveness_check)

    def test_signing_a_passing_retest_from_the_button_asks_before_closing(self):
        test = self._water(line_ids=self._water_lines(Free_chlorine=1.8))
        test.action_raise_ncr()
        ncr, capa, retest = test.ncr_id, test.ncr_id.capa_ids, test.retest_ids
        retest.line_ids.result = 0.5
        action = retest.with_context(fp_ask_closure=True).action_sign()
        self.assertEqual((action['res_model'], action['target']), ('fp.closure.wizard', 'new'))
        self.assertEqual(retest.state, 'signed')
        self.assertNotEqual((ncr.state, capa.state), ('closed', 'closed'))
        wizard = self.env['fp.closure.wizard'].browse(action['res_id'])
        self.assertEqual((wizard.ncr_ids, wizard.capa_ids), (ncr, capa))
        wizard.write({'decision': 'close', 'verification': 'Re-test passed', 'hold_decision': 'release'})
        wizard.action_confirm()
        self.assertEqual((ncr.state, capa.state, test.hold_id.state), ('closed', 'closed', 'closed'))

    def test_failing_retest_keeps_the_ncr_and_plans_the_next_retest(self):
        test = self._water(line_ids=self._water_lines(Free_chlorine=1.8), product_contact=False)
        test.action_raise_ncr()
        ncr = test.ncr_id
        self.assertEqual(ncr.severity, 'major')
        retest = test.retest_ids
        retest.line_ids.result = 2.5
        retest.action_raise_ncr()
        self.assertEqual(retest.ncr_id, ncr)
        self.assertEqual(ncr.severity, 'critical')
        self.assertEqual(len(ncr.capa_ids), 1)
        second = retest.retest_ids
        self.assertEqual(len(second), 1)
        self.assertEqual(second.name, test.name + '/RE2')
        # the root of the chain is the first test, and a pass at the end closes the investigation
        second.line_ids.result = 0.4
        second.action_sign()
        self.assertEqual(ncr.state, 'closed')

    def test_signing_a_passing_test_that_is_not_a_retest_closes_nothing(self):
        test = self._water(line_ids=self._water_lines(Free_chlorine=1.8))
        test.action_raise_ncr()
        other = self._water()
        other.action_sign()
        self.assertNotEqual(test.ncr_id.state, 'closed')

    def test_raise_ncr_only_for_a_failed_test(self):
        with self.assertRaises(UserError):
            self._water().action_raise_ncr()

    def test_water_failure_not_touching_product_is_major(self):
        test = self._water(line_ids=self._water_lines(Free_chlorine=0.0), product_contact=False)
        test.action_raise_ncr()
        self.assertTrue(test.ncr_id)
        self.assertEqual(test.ncr_id.severity, 'major')

    def test_water_test_needs_a_parameter_to_be_signed(self):
        test = self._water(line_ids=[])
        with self.assertRaises(UserError):
            test.action_sign()

    def test_water_line_limits_must_be_ordered(self):
        with self.assertRaises(UserError):
            self._water(line_ids=[(0, 0, {
                'parameter_id': self._param('pH').id, 'result': 7,
                'min_limit': 2.0, 'max_limit': 1.0})])

    def _param(self, name, source='process'):
        return self.env['fp.water.parameter'].search(
            [('name', '=', name), ('water_source', '=', source)], limit=1)

    def _water_lines(self, **results):
        lines = []
        for name, result in results.items():
            parameter = self._param(name.replace('_', ' '))
            lines.append((0, 0, {'parameter_id': parameter.id, 'result': result}))
        return lines

    def test_water_parameters_are_seeded_by_category(self):
        categories = set(self.env['fp.water.parameter'].search([]).mapped('category'))
        self.assertEqual(categories, {'micro', 'chemical', 'physical'})
        self.assertEqual(self._param('E. coli').max_limit, 0)
        for source in ('incoming', 'process', 'treated', 'wastewater'):
            self.assertTrue(self.env['fp.water.parameter'].search_count([('water_source', '=', source)]))

    def test_limits_differ_by_water_source(self):
        self.assertEqual(self._param('pH', 'wastewater').min_limit, 5.5)
        self.assertEqual(self._param('pH', 'process').min_limit, 6.5)
        self.assertEqual(self._param('Free chlorine', 'treated').max_limit, 0.5)
        self.assertEqual(self._param('Free chlorine', 'process').max_limit, 1.0)

    def test_parameter_name_is_unique_per_source_only(self):
        with self.assertRaises(UserError):
            self.env['fp.water.parameter'].create({'name': 'ph', 'water_source': 'process'})
        self.env['fp.water.parameter'].create({'name': 'Zinc', 'water_source': 'process'})
        self.env['fp.water.parameter'].create({'name': 'Zinc', 'water_source': 'treated'})

    def test_only_qc_analyst_changes_the_limit_of_a_parameter(self):
        parameter = self._param('pH')
        analyst = self.env['res.users'].create({
            'name': 'QC water', 'login': 'fp_qc_water', 'email': 'qcw@example.com',
            'group_ids': [(6, 0, [self.env.ref('fp_base.group_fp_qc').id])]})
        parameter.with_user(analyst).write({'min_limit': 6.8, 'max_limit': 8.0})
        self.assertEqual((parameter.min_limit, parameter.max_limit), (6.8, 8.0))
        with self.assertRaises(UserError):
            parameter.with_user(analyst).write({'name': 'Acidity'})
        with self.assertRaises(AccessError):
            parameter.with_user(analyst).unlink()
        with self.assertRaises(AccessError):
            self.env['fp.water.parameter'].with_user(analyst).create({'name': 'Zinc', 'water_source': 'process'})
        reader = self.env['res.users'].create({
            'name': 'Plain user', 'login': 'fp_plain_water', 'email': 'plain@example.com',
            'group_ids': [(6, 0, [self.env.ref('fp_base.group_fp_user').id])]})
        with self.assertRaises(AccessError):
            parameter.with_user(reader).write({'max_limit': 9})

    def test_test_line_takes_the_limit_of_its_parameter(self):
        parameter = self._param('pH')
        test = self._water(line_ids=[(0, 0, {'parameter_id': parameter.id, 'result': 7})])
        line = test.line_ids
        self.assertEqual((line.min_limit, line.max_limit), (parameter.min_limit, parameter.max_limit))

    def test_point_and_test_only_take_parameters_of_their_source(self):
        with self.assertRaises(UserError):
            self.env['fp.water.point'].create({
                'name': 'Outfall', 'plant_id': self.plant.id, 'water_source': 'wastewater',
                'parameter_ids': [(6, 0, self._param('pH', 'process').ids)]})
        point = self.env['fp.water.point'].create({
            'name': 'Outfall', 'plant_id': self.plant.id, 'water_source': 'wastewater',
            'parameter_ids': [(6, 0, self._param('pH', 'wastewater').ids)]})
        test = self._water(point_id=point.id, line_ids=[])
        self.assertEqual(test.water_source, 'wastewater')
        with self.assertRaises(UserError):
            test.write({'line_ids': [(0, 0, {'parameter_id': self._param('pH', 'process').id})]})
        test.write({'line_ids': [(0, 0, {'parameter_id': self._param('pH', 'wastewater').id, 'result': 7})]})
        self.assertEqual(test.result_state, 'pass')

    def test_water_test_with_parameters_passes(self):
        test = self._water(line_ids=self._water_lines(pH=7.2, Turbidity=0.4))
        self.assertEqual(len(test.line_ids), 2)
        ph = test.line_ids.filtered(lambda l: l.parameter_id.name == 'pH')
        self.assertEqual((ph.min_limit, ph.max_limit), (6.5, 8.5))
        self.assertEqual(test.result_state, 'pass')
        self.assertFalse(test.ncr_id)

    def test_one_failed_parameter_fails_the_test_with_one_ncr(self):
        test = self._water(line_ids=self._water_lines(pH=7.2, **{'E._coli': 3}))
        self.assertEqual(test.result_state, 'fail')
        self.assertEqual(test.line_ids.filtered(lambda l: l.result_state == 'fail').parameter_id.name, 'E. coli')
        self.assertFalse(test.ncr_id)
        test.action_raise_ncr()
        self.assertEqual(test.ncr_id.severity, 'critical')
        self.assertEqual(len(test.ncr_id.capa_ids), 1)
        self.assertIn('E. coli', test.ncr_id.description)

    def test_failed_parameter_added_to_draft_test_fails_the_test(self):
        test = self._water(line_ids=self._water_lines(pH=7.2))
        self.assertEqual(test.result_state, 'pass')
        test.write({'line_ids': self._water_lines(Turbidity=5)})
        self.assertEqual(test.result_state, 'fail')
        self.assertFalse(test.ncr_id)

    def test_signed_water_test_lines_are_locked(self):
        test = self._water(line_ids=self._water_lines(pH=7.2))
        test.action_sign()
        with self.assertRaises(UserError):
            test.line_ids.result = 9
        with self.assertRaises(UserError):
            test.write({'line_ids': self._water_lines(Turbidity=0.1)})

    def test_micro_sample_needs_neutralizer_to_be_signed(self):
        test = self._water(line_ids=self._water_lines(**{'E._coli': 0}))
        self.assertTrue(test.has_micro)
        with self.assertRaises(UserError):
            test.action_sign()
        test.neutralizer_added = True
        test.action_sign()
        self.assertEqual(test.state, 'signed')
        chemical = self._water(line_ids=self._water_lines(pH=7.2))
        self.assertFalse(chemical.has_micro)
        chemical.action_sign()

    def test_cron_plans_a_test_like_a_manual_one(self):
        point = self.env['fp.water.point'].create({
            'name': 'RO outlet', 'plant_id': self.plant.id, 'frequency': 'daily',
            'parameter_ids': [(6, 0, (self._param('pH') | self._param('E. coli')).ids)]})
        point.next_due = '2000-01-01'
        self.env['fp.water.point']._cron_plan_tests()
        test = point.test_ids
        self.assertEqual(len(test), 1)
        self.assertTrue(test.water_planned)
        self.assertEqual(len(test.line_ids), 2)
        # every line is judged by its result, as on a manual test; no NCR is opened by the cron
        self.assertTrue(all(test.line_ids.mapped('result_state')))
        self.assertFalse(test.ncr_id)
        # a second run does not plan another while one is open
        point.next_due = '2000-01-01'
        self.env['fp.water.point']._cron_plan_tests()
        self.assertEqual(len(point.test_ids), 1)

    def test_result_entered_in_the_form_of_a_planned_test_is_judged(self):
        point = self.env['fp.water.point'].create({
            'name': 'RO outlet 2', 'plant_id': self.plant.id, 'frequency': 'daily',
            'parameter_ids': [(6, 0, (self._param('pH') | self._param('E. coli')).ids)]})
        point.next_due = '2000-01-01'
        self.env['fp.water.point']._cron_plan_tests()
        test = point.test_ids
        with Form(test) as form:
            for index in range(2):
                with form.line_ids.edit(index) as line:
                    line.result = 10 if line.parameter_id.name == 'pH' else 0
            self.assertEqual(form.result_state, 'fail')
        self.assertEqual(test.result_state, 'fail')
        with Form(test) as form:
            for index in range(2):
                with form.line_ids.edit(index) as line:
                    line.result = 7 if line.parameter_id.name == 'pH' else 0
            self.assertEqual(form.result_state, 'pass')

    def test_cron_does_not_plan_a_test_that_is_not_due(self):
        point = self.env['fp.water.point'].create({
            'name': 'Tank', 'plant_id': self.plant.id, 'parameter_ids': [(6, 0, self._param('pH').ids)]})
        self.env['fp.water.point']._cron_plan_tests()
        self.assertFalse(point.test_ids)

    def test_copy_of_a_water_test_starts_fresh(self):
        test = self._water(line_ids=self._water_lines(pH=12, **{'E._coli': 3}))
        test.action_raise_ncr()
        test.neutralizer_added = True
        test.action_sign()
        copy = test.copy()
        self.assertEqual(copy.state, 'draft')
        self.assertFalse(copy.ncr_id or copy.signed_by or copy.neutralizer_added)
        self.assertNotEqual(copy.name, test.name)
        self.assertEqual(copy.line_ids.mapped('parameter_id'), test.line_ids.mapped('parameter_id'))
        self.assertEqual(set(copy.line_ids.mapped('result')), {0.0})
        ph = copy.line_ids.filtered(lambda l: l.parameter_id.name == 'pH')
        self.assertEqual((ph.min_limit, ph.max_limit), (6.5, 8.5))
        self.assertFalse(copy.retest_of_id or copy.retest_ids)

    def test_raise_ncr_button_shows_only_for_a_failed_test(self):
        arch = self.env['fp.water.test'].get_view(view_type='form')['arch']
        buttons = [b for b in re.findall(r'<button[^>]*>', arch) if 'action_raise_ncr' in b]
        self.assertEqual(len(buttons), 1)
        self.assertIn("result_state != 'fail'", buttons[0])
        self.assertIn('ncr_id', buttons[0])
        self.assertIn('not ncr_enabled', buttons[0])
        retest_buttons = [b for b in re.findall(r'<button[^>]*>', arch) if 'action_create_retest' in b]
        self.assertEqual(len(retest_buttons), 1)
        self.assertIn("result_state != 'fail'", retest_buttons[0])
        self.assertRegex(retest_buttons[0], r'or ncr_enabled"')
        for name in ('action_view_ncr', 'action_view_capa', 'action_view_retests'):
            self.assertIn(name, arch)
        self.assertNotIn('action_raise_incident', arch)

    def test_external_lab_needs_a_name(self):
        with self.assertRaises(UserError):
            self._water(lab_type='external')
        self.assertTrue(self._water(lab_type='external', lab_name='Accredited Lab').id)

    def test_water_point_due_date_follows_frequency(self):
        point = self.env['fp.water.point'].create({
            'name': 'Boiler feed', 'plant_id': self.plant.id, 'frequency': 'weekly',
            'parameter_ids': [(6, 0, self._param('pH').ids)]})
        first_due = point.next_due
        self.assertFalse(point.last_test_date)
        self._water(point_id=point.id, date='2030-01-01 08:00:00').action_sign()
        self.assertEqual(point.test_count, 1)
        self.assertEqual(point.action_view_tests()['domain'], [('point_id', '=', point.id)])
        self.assertEqual(str(point.next_due), '2030-01-08')
        self.assertNotEqual(point.next_due, first_due)

    def test_foreign_body_holds_lot_and_opens_ncr(self):
        lot = self.env['stock.lot'].create({
            'name': 'LOT-F', 'product_id': self.env['product.product'].create(
                {'name': 'Sauce', 'is_storable': True, 'tracking': 'lot'}).id})
        record = self.env['fp.foreign.body'].create({
            'plant_id': self.plant.id, 'body_type': 'metal', 'found_where': 'Filler', 'lot_id': lot.id})
        self.assertTrue(record.name.startswith('FB/'))
        self.assertEqual(record.hold_id.lot_id, lot)
        self.assertEqual(record.ncr_id.severity, 'critical')
        self.assertEqual(len(record.ncr_id.capa_ids), 1)

    def test_finding_follows_the_creates_capa_setting_of_its_hold_reason(self):
        reason = self.env.ref('fp_safety.hold_reason_foreign_body')
        reason.creates_capa = False
        lot = self.env['stock.lot'].create({
            'name': 'LOT-G', 'product_id': self.env['product.product'].create(
                {'name': 'Jam', 'is_storable': True, 'tracking': 'lot'}).id})
        record = self.env['fp.foreign.body'].create({
            'plant_id': self.plant.id, 'body_type': 'metal', 'found_where': 'Filler', 'lot_id': lot.id})
        self.assertTrue(record.ncr_id)
        self.assertFalse(record.ncr_id.capa_ids)

    def test_rm_treatment_uses_its_hold_reason_settings(self):
        reason = self.env['fp.rm.treatment']._fp_chosen_reason()
        self.assertEqual((reason.code, reason.creates_ncr, reason.creates_capa), ('rm_treatment_failed', True, True))

    def test_rm_treatment_ncr_and_capa_follow_the_hold_reason(self):
        reason = self.env.ref('fp_safety.hold_reason_rm_treatment_failed')
        product = self.env['product.product'].create({'name': 'Spinach', 'is_storable': True, 'tracking': 'lot'})

        def failed_treatment(name):
            lot = self.env['stock.lot'].create({'name': name, 'product_id': product.id})
            return self.env['fp.rm.treatment'].create({
                'plant_id': self.plant.id, 'treatment_type': 'washing', 'product_id': product.id, 'lot_id': lot.id,
                'line_ids': [(0, 0, {'name': 'Water temperature', 'min_limit': 10, 'max_limit': 20, 'actual': 30})]})

        # NCR on and CAPA on: both
        record = failed_treatment('LOT-R1')
        self.assertTrue(record.ncr_id and record.ncr_id.capa_ids)
        # NCR on and CAPA off: the NCR only
        reason.creates_capa = False
        record = failed_treatment('LOT-R2')
        self.assertTrue(record.ncr_id)
        self.assertFalse(record.ncr_id.capa_ids)
        # NCR off: neither, the lot is still held
        reason.write({'creates_ncr': False})
        record = failed_treatment('LOT-R3')
        self.assertFalse(record.ncr_id or record.hold_id.ncr_id)
        self.assertEqual(record.hold_id.state, 'open')

    def test_foreign_body_without_lot_holds_the_record(self):
        record = self.env['fp.foreign.body'].create({
            'plant_id': self.plant.id, 'body_type': 'hair', 'found_where': 'Packing table'})
        self.assertTrue(record.hold_id)
        self.assertEqual(record.ncr_id.severity, 'major')

    def test_alert_names_exist(self):
        codes = self.env['fp.alert.event'].search([]).mapped('code')
        for code in ('prp_pest_activity', 'prp_water_out_of_limit', 'prp_water_due', 'prp_water_overdue', 'prp_foreign_body'):
            self.assertIn(code, codes)


@tagged('post_install', '-at_install')
class TestHygieneSignoff(FpSafetyCommon):

    def setUp(self):
        super().setUp()
        self.equipment = self.env['maintenance.equipment'].create({
            'name': 'Slicer', 'fp_food_contact': True})
        self.request = self.env['maintenance.request'].create({
            'name': 'Replace blade', 'equipment_id': self.equipment.id})
        self.other = self.env['res.users'].create({
            'name': 'Second', 'login': 'fp_second', 'email': 'second@example.com',
            'group_ids': [(6, 0, [self.env.ref('fp_safety.group_fp_food_safety').id])]})

    def _signoff(self, **extra):
        values = {'request_id': self.request.id}
        values.update(extra)
        return self.env['fp.hygiene.signoff'].create(values)

    def _tick(self, signoff):
        signoff.write({'food_grade_lubricant': True, 'tools_counted': True,
                       'area_cleaned': True, 'no_loose_parts': True})

    def test_request_needs_signoff_only_on_food_contact_equipment(self):
        self.assertTrue(self.request.fp_hygiene_required)
        self.assertEqual(self.request.fp_signoff_state, 'pending')
        plain = self.env['maintenance.request'].create({
            'name': 'Paint', 'equipment_id': self.env['maintenance.equipment'].create({'name': 'Shelf'}).id})
        self.assertEqual(plain.fp_signoff_state, 'not_required')

    def test_all_checks_needed_to_verify(self):
        signoff = self._signoff()
        with self.assertRaises(UserError):
            signoff.with_user(self.other).action_verify()

    def test_second_person_verifies(self):
        signoff = self._signoff()
        self._tick(signoff)
        with self.assertRaises(UserError):
            signoff.action_verify()  # the person who checked cannot verify
        signoff.with_user(self.other).action_verify()
        self.assertEqual(signoff.state, 'verified')
        self.assertEqual(self.request.fp_signoff_state, 'signed')
        with self.assertRaises(UserError):
            signoff.area_cleaned = False

    def test_finished_maintenance_without_signoff_is_pending(self):
        self.assertFalse(self.equipment._fp_hygiene_pending_requests())
        done_stage = self.env['maintenance.stage'].search([('done', '=', True)], limit=1)
        self.request.stage_id = done_stage
        self.assertEqual(self.equipment._fp_hygiene_pending_requests(), self.request)
        signoff = self._signoff()
        self._tick(signoff)
        signoff.with_user(self.other).action_verify()
        self.assertFalse(self.equipment._fp_hygiene_pending_requests())

    def test_ccp_reading_blocked_until_signoff(self):
        plan = self._make_plan()
        plan_ccp = self._add_ccp(plan)
        plan.action_activate()
        self.equipment.write({'fp_calibration_required': True, 'fp_calibration_interval': 365})
        self.env['fp.calibration'].create({'equipment_id': self.equipment.id, 'result': 'pass'})
        done_stage = self.env['maintenance.stage'].search([('done', '=', True)], limit=1)
        self.request.stage_id = done_stage
        with self.assertRaises(UserError):
            self.env['fp.ccp.log'].create({
                'plan_ccp_id': plan_ccp.id, 'value': 80.0, 'equipment_id': self.equipment.id})
        signoff = self._signoff()
        self._tick(signoff)
        signoff.with_user(self.other).action_verify()
        log = self.env['fp.ccp.log'].create({
            'plan_ccp_id': plan_ccp.id, 'value': 80.0, 'equipment_id': self.equipment.id})
        self.assertEqual(log.result, 'pass')
