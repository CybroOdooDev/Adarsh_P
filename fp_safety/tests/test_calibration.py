# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import FpSafetyCommon


@tagged('post_install', '-at_install')
class TestCalibration(FpSafetyCommon):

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
        self.assertFalse(cal.next_due_date)

    def test_calibration_is_evidence(self):
        cal = self._calibrate()
        with self.assertRaises(UserError):
            cal.result = 'fail'
        with self.assertRaises(UserError):
            cal.unlink()

    def test_future_date_refused(self):
        with self.assertRaises(UserError):
            self._calibrate(date=self.today + timedelta(days=1))

    def test_ccp_reading_blocked_without_calibration(self):
        plan = self._make_plan()
        self._add_ccp(plan)
        plan.action_activate()
        values = {'plan_ccp_id': plan.plan_ccp_ids.id, 'value': 80.0, 'equipment_id': self.equipment.id}
        with self.assertRaises(UserError):
            self.env['fp.ccp.log'].create(values)
        self._calibrate()
        self.assertTrue(self.env['fp.ccp.log'].create(values))

    def test_cron_runs(self):
        self.env['maintenance.equipment']._cron_fp_calibration_alerts()
