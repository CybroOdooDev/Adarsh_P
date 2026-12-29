# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import FpCommon


@tagged('post_install', '-at_install')
class TestCalibration(FpCommon):

    def setUp(self):
        super().setUp()
        self.equipment = self.env['maintenance.equipment'].create({
            'name': 'Probe 1', 'fp_calibration_required': True, 'fp_calibration_interval': 100})
        self.today = fields.Date.context_today(self.env['fp.calibration'])

    def _calibrate(self, result='pass', date=None, **extra):
        values = {'equipment_id': self.equipment.id, 'result': result, 'calibration_date': date or self.today}
        values.update(extra)
        return self.env['fp.calibration'].create(values)

    def test_never_calibrated(self):
        self.assertEqual(self.equipment.fp_calibration_state, 'never')

    def test_not_required(self):
        other = self.env['maintenance.equipment'].create({'name': 'Chair'})
        self.assertEqual(other.fp_calibration_state, 'not_required')

    def test_pass_sets_next_due_and_valid(self):
        cal = self._calibrate()
        self.assertEqual(cal.next_due_date, self.today + timedelta(days=100))
        self.assertEqual(self.equipment.fp_calibration_state, 'valid')
        self.assertEqual(self.equipment.fp_last_calibration_date, self.today)

    def test_due_soon_and_overdue(self):
        self._calibrate(date=self.today - timedelta(days=80))
        self.assertEqual(self.equipment.fp_calibration_state, 'due_soon')
        old = self.env['maintenance.equipment'].create({
            'name': 'Old probe', 'fp_calibration_required': True, 'fp_calibration_interval': 30})
        self.env['fp.calibration'].create({
            'equipment_id': old.id, 'calibration_date': self.today - timedelta(days=60)})
        self.assertEqual(old.fp_calibration_state, 'overdue')
        found = self.env['maintenance.equipment'].search([('fp_calibration_state', '=', 'overdue')])
        self.assertIn(old, found)
        self.assertNotIn(self.equipment, found)

    def test_failed_calibration_opens_hold_and_ncr(self):
        cal = self._calibrate(result='fail')
        self.assertEqual(self.equipment.fp_calibration_state, 'failed')
        self.assertTrue(cal.hold_id)
        self.assertTrue(cal.ncr_id)
        self.assertEqual(len(cal.ncr_id.capa_ids), 1)
        self.assertFalse(cal.action_fp_review_records())
        self.assertFalse(cal.next_due_date)
        self.assertEqual(cal.maintenance_request_id.equipment_id, self.equipment)
        self.assertEqual(cal.maintenance_request_id.maintenance_type, 'corrective')

    def test_second_failure_reuses_open_repair_request(self):
        first = self._calibrate(result='fail')
        second = self._calibrate(result='fail')
        self.assertEqual(first.maintenance_request_id, second.maintenance_request_id)

    def test_pass_closes_repair_request_and_keeps_quality_records_open(self):
        failed = self._calibrate(result='fail')
        self._calibrate()
        self.assertTrue(failed.maintenance_request_id.stage_id.done)
        self.assertEqual(failed.hold_id.state, 'open')
        self.assertEqual(failed.ncr_id.state, 'review')
        self.assertIn('passed calibration', ''.join(failed.ncr_id.message_ids.mapped('body')))

    def test_backdated_pass_changes_nothing(self):
        failed = self._calibrate(result='fail')
        self._calibrate(date=self.today - timedelta(days=5))
        self.assertFalse(failed.maintenance_request_id.stage_id.done)

    def test_calibration_is_evidence(self):
        cal = self._calibrate()
        with self.assertRaises(UserError):
            cal.result = 'fail'
        with self.assertRaises(UserError):
            cal.unlink()

    def test_future_date_refused(self):
        with self.assertRaises(UserError):
            self._calibrate(date=self.today + timedelta(days=1))

    def test_cron_runs(self):
        self.env['maintenance.equipment']._cron_fp_calibration_alerts()

    def test_review_wizard_keeps_or_closes(self):
        failed = self._calibrate(result='fail')
        passed = self._calibrate()
        self.assertTrue(passed.fp_review_pending)
        action = passed.action_fp_review_records()
        wizard = self.env['fp.closure.wizard'].browse(action['res_id'])
        self.assertEqual(wizard.ncr_ids, failed.ncr_id)
        wizard.action_confirm()
        self.assertEqual(failed.ncr_id.state, 'review')
        wizard.write({'decision': 'close', 'verification': 'Readings checked', 'hold_decision': 'release'})
        wizard.action_confirm()
        self.assertEqual((failed.ncr_id.state, failed.hold_id.state), ('closed', 'closed'))
        self.assertFalse(passed.action_fp_review_records())
