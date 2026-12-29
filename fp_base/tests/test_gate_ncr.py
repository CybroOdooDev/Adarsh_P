# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import api, models
from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import FpCommon


@tagged('post_install', '-at_install')
class TestGateAndNcr(FpCommon):

    def test_unknown_event(self):
        with self.assertRaises(UserError):
            self.env['fp.gate'].check('nope')

    def test_all_nine_events_pass_without_rules(self):
        for event in ('stage_start', 'stage_complete', 'ccp_entry', 'qc_entry', 'receipt_validate',
                      'putaway', 'dispatch', 'label_check'):
            self.assertTrue(self.env['fp.gate'].check(event, self.lot)['passed'], event)

    def test_sign_off_needs_reason(self):
        result = self.env['fp.gate'].with_user(self.qc_user).check('sign_off', self.lot)
        self.assertFalse(result['passed'])
        result = self.env['fp.gate'].with_user(self.qc_user).with_context(fp_reason='ok').check('sign_off', self.lot)
        self.assertTrue(result['passed'])

    def test_gate_override_needs_qa_and_is_logged(self):
        gate = self.env['fp.gate']
        with self.assertRaises(UserError):
            gate.with_user(self.qc_user).enforce('sign_off', self.lot)
        with self.assertRaises(UserError):
            gate.with_user(self.qc_user).with_context(fp_override_reason='x').enforce('sign_off', self.lot)
        result = gate.with_user(self.qa_user).with_context(fp_override_reason='Audit asked').enforce('sign_off', self.lot)
        self.assertTrue(result['overridden'])
        self.assertEqual(self.env['fp.override'].search([('event', '=', 'sign_off')]).reason, 'Audit asked')

    def test_ncr_lifecycle_and_close_rights(self):
        hold = self.env['fp.hold'].create_hold(self.lot, 'manual', 'fp_base', 'Odd smell')
        ncr = self.env['fp.ncr'].create({
            'description': 'Odd smell', 'lot_id': self.lot.id, 'hold_id': hold.id, 'severity': 'major',
        })
        self.assertTrue(ncr.name.startswith('NCR/'))
        ncr.action_review()
        self.assertEqual(ncr.state, 'review')
        with self.assertRaises(UserError):
            ncr.with_user(self.qc_user).action_close('done', 'release')
        with self.assertRaises(UserError):
            ncr.with_user(self.qa_user).action_close('done')
        with self.assertRaises(UserError):
            ncr.with_user(self.qa_user).action_close('', 'release')
        ncr.with_user(self.qa_user).action_close('Cleaned and rechecked', 'release')
        self.assertEqual(ncr.state, 'closed')
        self.assertEqual(hold.state, 'closed')
