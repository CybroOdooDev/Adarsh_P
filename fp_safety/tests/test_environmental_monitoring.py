# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
import re

from lxml import etree

from odoo import fields
from odoo.exceptions import UserError, ValidationError
from odoo.tests import tagged

from .common import FpSafetyCommon


@tagged('post_install', '-at_install')
class TestEnvironmentalMonitoring(FpSafetyCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(user=cls.safety_user)
        cls.tpc = cls.env.ref('fp_safety.em_org_tpc')
        cls.listeria = cls.env.ref('fp_safety.em_org_listeria_spp')
        cls.plant = cls.env['stock.warehouse'].search([('company_id', '=', cls.env.company.id)], limit=1)
        cls.filling = cls.env['fp.production.area'].create({'name': 'Filling room', 'plant_id': cls.plant.id})
        cls.site = cls.env['fp.em.site'].create({
            'plant_id': cls.plant.id, 'line_id': cls.filling.id, 'zone': '1', 'frequency': 'weekly',
            'test_ids': [(0, 0, {'organism_id': cls.tpc.id}), (0, 0, {'organism_id': cls.listeria.id})],
        })

    def _fill_sampling(self, sample):
        """Fill the details a sample needs before it can be collected."""
        sample.write({
            'sampled_at': fields.Datetime.now(), 'shift': 'morning', 'production_status': 'running',
        })

    def _results(self, counts, site=None):
        sample = self.env['fp.em.sample'].create({'site_id': (site or self.site).id})
        self.assertEqual(len(sample.line_ids), 2)
        self._fill_sampling(sample)
        sample.action_collect()
        for line in sample.line_ids:
            line.count = counts[line.organism_id]
        sample.action_enter_results()
        return sample

    def _finish(self, sample):
        sample.action_verify()
        sample.action_close()

    def test_incubation_due_is_per_line_and_blocks_early_results(self):
        self.listeria.incubation_hours = 48
        sample = self.env['fp.em.sample'].create({'site_id': self.site.id})
        self._fill_sampling(sample)
        sample.action_collect()
        listeria_line = sample.line_ids.filtered(lambda l: l.organism_id == self.listeria)
        tpc_line = sample.line_ids - listeria_line
        self.assertTrue(listeria_line.incubation_due)
        self.assertFalse(tpc_line.incubation_due, "A test without incubation has no due time.")
        self.assertEqual(sample.result_due, listeria_line.incubation_due)
        for line in sample.line_ids:
            line.count = 0
        with self.assertRaises(UserError):
            sample.action_enter_results()
        listeria_line.incubation_start = fields.Datetime.subtract(fields.Datetime.now(), hours=49)
        sample.action_enter_results()
        self.assertEqual(sample.state, 'result')

    def test_pass_goes_through_verify_and_close(self):
        sample = self._results({self.tpc: 10, self.listeria: 0})
        self.assertEqual((sample.state, sample.result, bool(sample.ncr_id)), ('result', 'pass', False))
        self.assertEqual(sample.analyst_id, self.env.user)
        self._finish(sample)
        self.assertEqual(sample.state, 'done')
        self.assertTrue(sample.verified_by_id)

    def test_alert_opens_ncr_capa_and_retest(self):
        sample = self._results({self.tpc: 70, self.listeria: 0})
        self.assertEqual(sample.result, 'alert')
        self.assertEqual(sample.ncr_id.severity, 'minor')
        self.assertEqual(len(sample.capa_ids), 1)
        self.assertEqual(len(sample.retest_ids), 1)
        self.assertFalse(self.site.area_hold)

    def test_fail_zone1_holds_area_until_retest_passes(self):
        sample = self._results({self.tpc: 150, self.listeria: 0})
        self.assertEqual((sample.result, sample.ncr_id.severity), ('action', 'critical'))
        self.assertTrue(self.site.area_hold)
        sample.action_verify()
        with self.assertRaises(UserError):
            sample.action_close()  # re-test not done yet
        retest = sample.retest_ids
        self.assertEqual(retest.retest_of_id, sample)
        self._fill_sampling(retest)
        retest.action_collect()
        for line in retest.line_ids:
            line.count = 1 if line.organism_id == self.tpc else 0
        retest.action_enter_results()
        self.assertEqual(retest.result, 'pass')
        self._finish(retest)
        sample.action_close()
        self.assertEqual(sample.state, 'done')
        self.site.action_release_hold()
        self.assertFalse(self.site.area_hold)

    def _retest_result(self, retest, tpc_count):
        self._fill_sampling(retest)
        retest.action_collect()
        for line in retest.line_ids:
            line.count = tpc_count if line.organism_id == self.tpc else 0
        retest.action_enter_results()

    def test_hold_reason_raises_a_hold_that_shares_the_ncr(self):
        reason = self.env.ref('fp_safety.hold_reason_em_excursion')
        sample = self.env['fp.em.sample'].create({'site_id': self.site.id, 'hold_reason_id': reason.id})
        self._fill_sampling(sample)
        sample.action_collect()
        for line in sample.line_ids:
            line.count = 150 if line.organism_id == self.tpc else 0
        sample.action_enter_results()
        hold = sample.hold_id
        self.assertEqual((hold.reason_id, hold.state, hold.ncr_id), (reason, 'open', sample.ncr_id))
        self.assertEqual(sample.ncr_id.hold_id, hold)
        self.assertEqual(sample.action_view_hold()['res_id'], hold.id)
        self.assertEqual(self.env['fp.ncr'].search_count([('source_res_id', '=', sample.id)]), 1)

    def _fail_with_reason(self, reason):
        sample = self.env['fp.em.sample'].create({'site_id': self.site.id, 'hold_reason_id': reason.id if reason else False})
        self._fill_sampling(sample)
        sample.action_collect()
        for line in sample.line_ids:
            line.count = 150 if line.organism_id == self.tpc else 0
        sample.action_enter_results()
        return sample

    def test_sample_takes_the_em_over_limit_reason(self):
        sample = self.env['fp.em.sample'].create({'site_id': self.site.id})
        self.assertEqual(sample.hold_reason_id.code, 'em_over_limit')

    def test_no_hold_reason_raises_no_hold_and_still_opens_ncr_and_capa(self):
        sample = self._fail_with_reason(False)
        self.assertFalse(sample.hold_id)
        self.assertTrue(sample.ncr_id and sample.capa_ids)

    def test_a_failed_area_is_held_and_restricted_until_qa_releases_it(self):
        area = self.site.line_id
        self.assertFalse(area._fp_hold_message())
        sample = self._fail_with_reason(False)
        self.assertEqual(sample.result, 'action')
        self.assertTrue(self.site.area_hold)
        self.assertIn(area.display_name, area._fp_hold_message())
        self.assertTrue(area.on_hold)
        self.site.with_user(self.env.ref('base.user_admin')).action_release_hold()
        self.assertFalse(area._fp_hold_message())

    def test_hold_reason_settings_decide_the_ncr_and_the_capa(self):
        reasons = self.env['fp.hold.reason'].sudo()
        no_capa = reasons.create({'name': 'EM review', 'code': 'em_review', 'creates_ncr': True})
        sample = self._fail_with_reason(no_capa)
        self.assertTrue(sample.ncr_id)
        self.assertFalse(sample.capa_ids)
        no_ncr = reasons.create({'name': 'EM note', 'code': 'em_note'})
        sample = self._fail_with_reason(no_ncr)
        self.assertFalse(sample.ncr_id or sample.capa_ids)
        self.assertEqual(len(sample.retest_ids), 1)
        self.assertTrue(sample.hold_id)  # a critical fail still holds

    def test_failed_retest_keeps_one_ncr_and_chains_retests(self):
        sample = self._results({self.tpc: 150, self.listeria: 0})
        ncr, capa = sample.ncr_id, sample.capa_ids
        sample.action_verify()
        retest1 = sample.retest_ids
        self._retest_result(retest1, 150)  # fails again
        self.assertEqual(retest1.result, 'action')
        self.assertEqual(retest1.ncr_id, ncr)
        self.assertEqual(self.env['fp.ncr'].search_count([('source_res_id', 'in', (sample | retest1).ids)]), 1)
        self.assertEqual(retest1.capa_count, 1)
        retest2 = retest1.retest_ids
        self.assertEqual(len(retest2), 1)
        retest1.action_verify()
        with self.assertRaises(UserError):
            retest1.action_close()  # no passing re-test yet
        self._retest_result(retest2, 1)
        self.assertEqual(retest2.result, 'pass')
        self._finish(retest2)
        self.assertEqual((sample.state, retest1.state, retest2.state), ('done', 'done', 'done'))
        self.assertEqual(capa, sample.capa_ids)

    def test_passing_retest_closes_ncr_and_capa(self):
        sample = self._results({self.tpc: 150, self.listeria: 0})
        ncr, capa = sample.ncr_id, sample.capa_ids
        self.assertEqual((ncr.state, capa.state == 'closed'), ('review', False))
        sample.action_verify()
        retest = sample.retest_ids
        self._retest_result(retest, 1)
        self.assertEqual(retest.result, 'pass')
        retest.action_verify()
        # still open until QA closes the passing re-test
        self.assertEqual((ncr.state, capa.state == 'closed'), ('review', False))
        retest.action_close()
        self.assertEqual(capa.state, 'closed')
        self.assertEqual(ncr.state, 'closed')
        self.assertEqual(sample.state, 'done')
        for text in (ncr.close_reason, capa.effectiveness_check):
            self.assertIn(retest.name, text)
            self.assertIn(sample.name, text)
            self.assertIn(self.env.user.name, text, "who verified it")
            self.assertIn('Results:', text)
            self.assertIn(self.tpc.name, text)
        self.assertEqual(ncr.close_reason, capa.effectiveness_check)

    def test_passing_retest_after_a_failed_one_closes_the_single_ncr(self):
        sample = self._results({self.tpc: 70, self.listeria: 0})
        ncr, capa = sample.ncr_id, sample.capa_ids
        sample.action_verify()
        retest1 = sample.retest_ids
        self._retest_result(retest1, 150)
        retest1.action_verify()
        self.assertEqual(ncr.state, 'review')
        retest2 = retest1.retest_ids
        self.assertEqual(retest1.name, sample.name + '/RE1')
        self.assertEqual(retest2.name, sample.name + '/RE2', "a re-test of a re-test keeps counting")
        self._retest_result(retest2, 1)
        self._finish(retest2)
        self.assertEqual((ncr.state, capa.state), ('closed', 'closed'))
        self.assertEqual((sample.state, retest1.state, retest2.state), ('done', 'done', 'done'))

    def test_passing_retest_asks_before_closing(self):
        sample = self._results({self.tpc: 150, self.listeria: 0})
        ncr, capa = sample.ncr_id, sample.capa_ids
        sample.action_verify()
        retest = sample.retest_ids
        self._retest_result(retest, 1)
        retest.action_verify()
        action = retest.with_context(fp_ask_closure=True).action_close()
        wizard = self.env['fp.closure.wizard'].browse(action['res_id'])
        self.assertEqual((wizard.ncr_ids, wizard.capa_ids), (ncr, capa))
        self.assertNotEqual(capa.state, 'closed')
        wizard.write({'decision': 'close', 'verification': 'Swab clean', 'hold_decision': 'release'})
        wizard.action_confirm()
        self.assertEqual((ncr.state, capa.state), ('closed', 'closed'))

    def test_failed_retest_does_not_close_ncr(self):
        sample = self._results({self.tpc: 150, self.listeria: 0})
        ncr, capa = sample.ncr_id, sample.capa_ids
        sample.action_verify()
        retest = sample.retest_ids
        self._retest_result(retest, 150)
        self.assertNotEqual(ncr.state, 'closed')
        self.assertNotEqual(capa.state, 'closed')

    def test_retest_form_shows_the_ncr_and_capa_of_the_investigation(self):
        arch = self.env['fp.em.sample'].get_view(view_type='form')['arch']
        self.assertIn('invisible="not root_ncr_id"', arch)
        self.assertNotIn('or retest_of_id">', arch.split('action_view_capa')[1].split('</button>')[0])
        sample = self._results({self.tpc: 150, self.listeria: 0})
        retest = sample.retest_ids
        self.assertEqual((retest.root_ncr_id, retest.capa_count), (sample.ncr_id, 1))
        self.assertEqual(retest.action_view_ncr()['res_id'], sample.ncr_id.id)

    def test_pathogen_is_critical_in_any_zone(self):
        site = self.site.copy({'zone': '3'})
        sample = self._results({self.tpc: 1, self.listeria: 1}, site=site)
        self.assertEqual(sample.ncr_id.severity, 'critical')
        self.assertTrue(site.area_hold)

    def test_all_results_required(self):
        sample = self.env['fp.em.sample'].create({'site_id': self.site.id})
        self._fill_sampling(sample)
        sample.action_collect()
        # Listeria (limits 0) starts as Pass, but the counted test still needs its result
        with self.assertRaises(UserError):
            sample.action_enter_results()
        sample.line_ids.filtered(lambda l: l.organism_id == self.tpc).count = 1
        sample.action_enter_results()
        self.assertEqual(sample.state, 'result')

    def test_area_must_belong_to_the_plant_of_the_sampling_point(self):
        other = self.env['stock.warehouse'].sudo().create({'name': 'Other plant', 'code': 'OPX'})
        domain = self.env['fp.em.site'].fields_get(['line_id'])['line_id']['domain']
        self.assertIn('plant_id', str(domain))
        with self.assertRaises(ValidationError):
            self.site.plant_id = other  # the area belongs to the first plant
        other_area = self.env['fp.production.area'].create({'name': 'Mixing', 'plant_id': other.id})
        self.site.write({'plant_id': other.id, 'line_id': other_area.id})
        self.assertEqual(self.site.line_id.plant_id, other)

    def test_changing_the_plant_clears_the_area(self):
        other = self.env['stock.warehouse'].sudo().create({'name': 'Other plant', 'code': 'OPX'})
        site = self.env['fp.em.site'].new({
            'plant_id': self.plant.id, 'line_id': self.filling.id, 'zone': '3'})
        site.plant_id = other
        site._onchange_plant_id()
        self.assertFalse(site.line_id)

    def test_site_code_comes_from_the_sequence_and_display_shows_the_area(self):
        second = self.env['fp.em.site'].create({
            'plant_id': self.plant.id, 'line_id': self.filling.id, 'zone': '3'})
        self.assertRegex(second.code, r'^SP/\d+$')
        self.assertNotEqual(second.code, self.site.code)
        self.assertEqual(second.display_name, '[%s] %s' % (second.code, self.filling.code))
        self.assertNotIn('name', self.env['fp.em.site']._fields)
        found = self.env['fp.em.site'].search([('display_name', 'ilike', second.code)])
        self.assertIn(second, found)

    def test_zone_limits_feed_the_site_tests(self):
        self.env['fp.em.limit'].search([('zone', '=', '2'), ('organism_id', '=', self.tpc.id)]).unlink()
        self.env['fp.em.limit'].create({
            'zone': '2', 'organism_id': self.tpc.id, 'target_limit': 1, 'alert_limit': 5, 'action_limit': 8,
            'reference_standard': 'customer'})
        site = self.env['fp.em.site'].create({
            'plant_id': self.plant.id,
            'line_id': self.env['fp.production.area'].create({'name': 'Packing room', 'plant_id': self.plant.id}).id, 'zone': '2', 'test_ids': [(0, 0, {'organism_id': self.tpc.id})]})
        self.assertEqual((site.test_ids.alert_limit, site.test_ids.action_limit), (5, 8))
        self.assertEqual(site.test_ids.reference_standard, 'customer')

    def test_cron_plans_one_open_sample(self):
        self.env['fp.em.site']._cron_generate_samples()
        self.env['fp.em.site']._cron_generate_samples()
        self.assertEqual(len(self.site.sample_ids), 1)

    def test_capa_is_linked_to_ncr_and_sample(self):
        sample = self._results({self.tpc: 150, self.listeria: 0})
        capa = sample.capa_ids
        self.assertEqual((capa.source, capa.ncr_id, capa.em_sample_id), ('em', sample.ncr_id, sample))
        self.assertEqual((sample.ncr_id.source, sample.ncr_id.source_model), ('fp_safety', 'fp.em.sample'))

    def test_ncr_cannot_close_before_its_capa(self):
        sample = self._results({self.tpc: 70, self.listeria: 0})
        with self.assertRaises(UserError):
            sample.ncr_id.sudo().action_close()

    def test_only_qa_can_release_hold(self):
        site = self.site.copy({'zone': '3'})
        self._results({self.tpc: 1, self.listeria: 1}, site=site)
        self.assertTrue(site.area_hold)
        with self.assertRaises(UserError):
            site.with_user(self.qc_user).action_release_hold()
        site.action_release_hold()
        self.assertFalse(site.area_hold)

    def test_only_qc_enters_results(self):
        sample = self.env['fp.em.sample'].create({'site_id': self.site.id})
        with self.assertRaises(UserError):
            sample.with_user(self.pm_user).line_ids[0].write({'count': 1})

    def test_feature_switch_hides_menus(self):
        menu = self.env.ref('fp_safety.menu_fp_em_samples')
        self.assertIn(menu.id, self.env['ir.ui.menu'].with_user(self.safety_user)._visible_menu_ids())
        self.env['res.config.settings'].sudo().create({'group_fp_safety_em': False}).execute()
        self.safety_user.invalidate_recordset()
        self.assertNotIn(menu.id, self.env['ir.ui.menu'].with_user(self.safety_user)._visible_menu_ids())

    def test_sample_form_pages_follow_the_stage(self):
        arch = self.env['fp.em.sample'].get_view(view_type='form')['arch']
        for page, states in (
                ('sampling_lab', "state not in ('planned', 'done', 'cancel')"),
                ('results', "state not in ('in_lab', 'result', 'done', 'cancel')"),
                ('signoff', "state not in ('verified', 'done', 'cancel')"),
                ('notes', "state not in ('done', 'cancel')")):
            self.assertIn('name="%s"' % page, arch)
            self.assertRegex(arch, r'name="%s"[^>]*invisible="%s"' % (page, re.escape(states)))

    def test_ncr_and_capa_from_a_sample_open_without_lot_hold_or_product(self):
        sample = self._results({self.listeria: 5, self.tpc: 50})
        self.assertTrue(sample.ncr_id and sample.capa_ids)
        ncr_action = sample.action_view_ncr()
        ncr_arch = etree.fromstring(self.env['fp.ncr'].get_view(ncr_action['views'][0][0], 'form')['arch'])
        # the fields of the NCR itself, not the columns of the lists that other modules add to the form
        ncr_fields = set(ncr_arch.xpath('//field[not(ancestor::field)]/@name'))
        self.assertFalse(ncr_fields & {'lot_id', 'hold_id', 'hold_reason_id', 'planned_deviation'})
        self.assertIn('severity', ncr_fields)
        capa_action = sample.action_view_capa()
        capa_form = [v for v, t in capa_action['views'] if t == 'form'][0]
        capa_arch = self.env['fp.capa'].get_view(capa_form, 'form')['arch']
        for hidden in ('product_id', 'lot_id'):
            self.assertNotIn('name="%s"' % hidden, capa_arch)
        self.assertIn('name="em_sample_id"', capa_arch)
        normal = self.env['fp.ncr'].get_view(view_type='form')['arch']
        self.assertIn('name="lot_id"', normal, "the normal NCR form is unchanged")

    def test_absence_test_starts_as_pass_and_fails_when_found(self):
        self.listeria.default_alert_limit = self.listeria.default_action_limit = 0
        site = self.env['fp.em.site'].create({
            'plant_id': self.plant.id, 'line_id': self.filling.id, 'zone': '3',
            'test_ids': [(0, 0, {'organism_id': self.listeria.id, 'alert_limit': 0, 'action_limit': 0}),
                         (0, 0, {'organism_id': self.tpc.id, 'alert_limit': 10, 'action_limit': 50})]})
        sample = self.env['fp.em.sample'].create({'site_id': site.id})
        absent = sample.line_ids.filtered(lambda l: l.organism_id == self.listeria)
        counted = sample.line_ids - absent
        self.assertEqual((absent.state, absent.count), ('pass', 0), "limits 0: absent = pass, no entry needed")
        self.assertEqual(counted.state, 'pending', "a counted test still waits for the lab")
        self._fill_sampling(sample)
        sample.action_collect()
        counted.count = 5
        sample.action_enter_results()
        self.assertEqual((sample.state, sample.result), ('result', 'pass'))
        self.assertFalse(sample.ncr_id)
        # found in the lab: any count above 0 fails
        second = self.env['fp.em.sample'].create({'site_id': site.id})
        self._fill_sampling(second)
        second.action_collect()
        second.line_ids.filtered(lambda l: l.organism_id == self.listeria).count = 1
        second.line_ids.filtered(lambda l: l.organism_id == self.tpc).count = 5
        second.action_enter_results()
        self.assertEqual(second.result, 'action')
        self.assertTrue(second.ncr_id)

    def test_hold_message_shows_only_on_a_failed_sample(self):
        arch = self.env['fp.em.sample'].get_view(view_type='form')['arch']
        self.assertRegex(arch, r'alert-danger[^>]*invisible="not area_hold or state in \(\'planned\', \'in_lab\'\) '
                               r'or result not in \(\'alert\', \'action\'\)"')

    def test_cancelled_sample_shows_a_cancelled_ribbon(self):
        arch = self.env['fp.em.sample'].get_view(view_type='form')['arch']
        self.assertRegex(arch, r'title="Cancelled"[^>]*invisible="state != \'cancel\'"')
        self.assertEqual(arch.count("\'planned\', \'in_lab\', \'cancel\'"), 3, "result ribbons stay off when cancelled")

    def test_counts_are_locked_once_confirmed(self):
        sample = self._results({self.tpc: 70, self.listeria: 0})
        self.assertEqual(sample.state, 'result')
        line = sample.line_ids.filtered(lambda l: l.organism_id == self.tpc)
        with self.assertRaises(UserError):
            line.count = 5
        sample.action_verify()
        with self.assertRaises(UserError):
            line.count = 5
        self.assertEqual(sample.result, 'alert', "the judged result did not move")

    def test_actions_refuse_a_wrong_stage(self):
        sample = self.env['fp.em.sample'].create({'site_id': self.site.id})
        with self.assertRaises(UserError):
            sample.action_verify()
        with self.assertRaises(UserError):
            sample.action_enter_results()
        with self.assertRaises(UserError):
            sample.action_close()
        self._fill_sampling(sample)
        sample.action_collect()
        with self.assertRaises(UserError):
            sample.action_collect()

    def test_no_reopen_once_a_retest_has_passed(self):
        sample = self._results({self.tpc: 150, self.listeria: 0})
        sample.action_verify()
        retest1 = sample.retest_ids
        self._retest_result(retest1, 150)
        retest1.action_verify()
        retest2 = retest1.retest_ids
        self.assertFalse(sample.reopen_locked or retest1.reopen_locked or retest2.reopen_locked)
        self._retest_result(retest2, 1)
        retest2.action_verify()
        # the passing re-test locks the whole chain, even before it is closed
        for each in (sample, retest1, retest2):
            self.assertTrue(each.reopen_locked, each.name)
            with self.assertRaises(UserError):
                each.action_reset()
        retest2.action_close()
        for each in (sample, retest1, retest2):
            self.assertTrue(each.reopen_locked)
        self.assertEqual((sample.ncr_id.state, sample.state), ('closed', 'done'))
        arch = self.env['fp.em.sample'].get_view(view_type='form')['arch']
        self.assertRegex(arch, r"action_reset[^>]*invisible=\"state not in \('result', 'verified', 'done'\) or reopen_locked\"")

    def test_a_plain_passing_sample_can_still_be_reopened(self):
        sample = self._results({self.tpc: 1, self.listeria: 0})
        self.assertFalse(sample.reopen_locked)
        self._finish(sample)
        sample.action_reset()
        self.assertEqual(sample.state, 'in_lab')
        sample.line_ids.filtered(lambda l: l.organism_id == self.tpc).count = 2  # editable again

    def test_retest_button_opens_the_form_for_one_retest(self):
        sample = self._results({self.tpc: 150, self.listeria: 0})
        action = sample.action_view_retests()
        self.assertEqual((action['view_mode'], action['res_id']), ('form', sample.retest_ids.id))
        sample.action_verify()
        self._retest_result(sample.retest_ids, 150)
        self.env['fp.em.sample'].create({
            'site_id': self.site.id, 'retest_of_id': sample.id})
        action = sample.action_view_retests()
        self.assertIn('list', action['view_mode'], "several re-tests open the list")

    def test_nothing_can_be_edited_after_the_investigation_is_closed(self):
        sample = self._results({self.tpc: 150, self.listeria: 0})
        ncr, capa = sample.ncr_id, sample.capa_ids
        sample.action_verify()
        retest = sample.retest_ids
        self._retest_result(retest, 1)
        self._finish(retest)
        self.assertEqual((sample.state, retest.state, ncr.state, capa.state), ('done', 'done', 'closed', 'closed'))
        for each in (sample, retest):
            with self.assertRaises(UserError):
                each.shift = 'night'
            with self.assertRaises(UserError):
                each.write({'sampled_at': fields.Datetime.now()})
            with self.assertRaises(UserError):
                each.line_ids[0].count = 3
            with self.assertRaises(UserError):
                each.line_ids[0].alert_limit = 99
            with self.assertRaises(UserError):
                each.line_ids[0].unlink()
            with self.assertRaises(UserError):
                each.unlink()
            each.message_post(body="chatter still works")
        with self.assertRaises(UserError):
            ncr.sudo().description = 'changed'
        with self.assertRaises(UserError):
            ncr.sudo().unlink()
        with self.assertRaises(UserError):
            capa.sudo().corrective_action = 'changed'
        with self.assertRaises(UserError):
            capa.sudo().action_reopen()
        with self.assertRaises(UserError):
            capa.sudo().action_cancel()
        with self.assertRaises(UserError):
            capa.sudo().unlink()
        self.assertEqual((ncr.state, capa.state), ('closed', 'closed'))

    def test_open_ncr_and_capa_and_a_reopened_sample_stay_editable(self):
        sample = self._results({self.tpc: 150, self.listeria: 0})
        sample.ncr_id.sudo().severity = 'major'  # open NCR can still be edited
        sample.capa_ids.sudo().corrective_action = 'Deep clean'
        plain = self._results({self.tpc: 1, self.listeria: 0}, site=self.site.copy({'zone': '3'}))
        self._finish(plain)
        with self.assertRaises(UserError):
            plain.shift = 'night'
        plain.action_reset()
        plain.shift = 'night'
        self.assertEqual(plain.shift, 'night')
