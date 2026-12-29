# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import FpSafetyCommon


@tagged('post_install', '-at_install')
class TestCalibrationGate(FpSafetyCommon):
    """Calibration itself lives in fp_base. This checks the CCP gate that reads it."""

    def setUp(self):
        super().setUp()
        self.equipment = self.env['maintenance.equipment'].create({
            'name': 'Probe 1', 'fp_calibration_required': True, 'fp_calibration_interval': 100})
        self.today = fields.Date.context_today(self.env['fp.calibration'])

    def _calibrate(self, result='pass', date=None, **extra):
        values = {'equipment_id': self.equipment.id, 'result': result, 'calibration_date': date or self.today}
        values.update(extra)
        return self.env['fp.calibration'].create(values)

    def test_ccp_reading_blocked_without_calibration(self):
        plan = self._make_plan()
        self._add_ccp(plan)
        plan.action_activate()
        values = {'plan_ccp_id': plan.plan_ccp_ids.id, 'value': 80.0, 'equipment_id': self.equipment.id}
        with self.assertRaises(UserError):
            self.env['fp.ccp.log'].create(values)
        self._calibrate()
        self.assertTrue(self.env['fp.ccp.log'].create(values))

    def test_reading_after_recalibration_food_contact_needs_signoff(self):
        self.equipment.fp_food_contact = True
        failed = self._calibrate(result='fail')
        self._calibrate()
        self.assertTrue(failed.maintenance_request_id.stage_id.done)
        self.assertEqual(failed.maintenance_request_id.fp_signoff_state, 'pending')

