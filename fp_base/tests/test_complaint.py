# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import FpCommon


@tagged('post_install', '-at_install')
class TestComplaint(FpCommon):

    def _complaint(self, **extra):
        values = {
            'partner_id': self.env['res.partner'].create({'name': 'Retail customer'}).id,
            'lot_id': self.lot.id, 'description': 'Foreign object found',
        }
        values.update(extra)
        return self.env['fp.complaint'].create(values)

    def test_complaint_opens_ncr_without_hold(self):
        complaint = self._complaint(severity='major')
        self.assertTrue(complaint.name.startswith('CMP/'))
        self.assertEqual(complaint.state, 'new')
        self.assertFalse(complaint.hold_id)
        self.assertEqual(complaint.ncr_id.lot_id, self.lot)
        self.assertEqual(complaint.ncr_id.severity, 'major')
        self.assertEqual(complaint.ncr_id.source_res_id, complaint.id)
        self.assertNotEqual(self.lot.fp_status, 'on_hold')

    def test_complaint_can_hold_the_lot(self):
        complaint = self._complaint(hold_lot=True)
        self.assertEqual(complaint.hold_id.state, 'open')
        self.assertEqual(complaint.hold_id.reason_id.code, 'complaint')
        self.assertEqual(complaint.ncr_id, complaint.hold_id.ncr_id)
        self.assertEqual(complaint.ncr_id.source_model, 'fp.complaint')
        self.assertEqual(self.lot.fp_status, 'on_hold')

    def test_hold_needs_lot(self):
        with self.assertRaises(UserError):
            self._complaint(hold_lot=True, lot_id=False)

    def test_close_needs_closed_ncr_reason_and_manager(self):
        complaint = self._complaint()
        complaint.action_investigate()
        self.assertEqual(complaint.state, 'investigating')
        with self.assertRaises(UserError):
            complaint.with_user(self.qc_user).action_close('done')
        with self.assertRaises(UserError):
            complaint.with_user(self.qa_user).action_close()
        with self.assertRaises(UserError):  # NCR still open
            complaint.with_user(self.qa_user).action_close('done')
        complaint.ncr_id.with_user(self.qa_user).action_close('Cause found')
        complaint.with_user(self.qa_user).action_close('Customer informed')
        self.assertEqual(complaint.state, 'closed')
        self.assertEqual(complaint.closed_by, self.qa_user)
