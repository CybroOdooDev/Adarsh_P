# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import FpSafetyCommon


@tagged('post_install', '-at_install')
class TestCorrectiveAction(FpSafetyCommon):

    def setUp(self):
        super().setUp()
        plan = self._make_plan()
        self._add_ccp(plan)
        plan.action_activate()
        self.plan_ccp = plan.plan_ccp_ids
        self.log = self.env['fp.ccp.log'].create({
            'plan_ccp_id': self.plan_ccp.id, 'value': 60.0, 'lot_id': self.lot.id})
        self.ncr = self.log.ncr_id

    def _action(self, **extra):
        values = {'ncr_id': self.ncr.id, 'description': 'Recook and re-measure the batch'}
        values.update(extra)
        return self.env['fp.corrective.action'].create(values)

    def _close_ncr(self, ncr=None):
        (ncr or self.ncr).with_user(self.qa_user).action_close(reason='Resolved', hold_decision='release')

    def test_creating_action_starts_ncr_review(self):
        self.assertEqual(self.ncr.state, 'open')
        action = self._action()
        self.assertEqual(action.state, 'open')
        self.assertTrue(action.name.startswith('CA/'))
        self.assertEqual(self.ncr.state, 'review')
        self.assertEqual(self.ncr.corrective_action_count, 1)
        self.assertEqual(action.lot_id, self.lot)

    def test_mark_done_needs_what_was_done(self):
        action = self._action()
        with self.assertRaises(UserError):
            action.action_done()
        action.action_taken = 'Recooked to 78 C, new reading taken'
        action.action_done()
        self.assertEqual((action.state, action.done_by), ('done', self.env.user))

    def test_verify_needs_note_and_role(self):
        action = self._action(action_taken='Recooked')
        with self.assertRaises(UserError):
            action.action_verify()  # not done yet
        action.action_done()
        with self.assertRaises(UserError):
            action.action_verify()  # no verification note
        action.verification_note = 'New reading 78 C passed; probe checked'
        with self.assertRaises(UserError):
            action.with_user(self.qc_user).action_verify()
        action.with_user(self.safety_user).action_verify()
        self.assertEqual(action.state, 'verified')
        self.assertEqual(action.verified_by, self.safety_user)

    def test_send_back_reopens_the_action(self):
        action = self._action(action_taken='Recooked')
        action.action_done()
        with self.assertRaises(UserError):
            action.action_send_back()
        action.verification_note = 'Reading not recorded'
        action.action_send_back()
        self.assertEqual(action.state, 'open')
        self.assertFalse(action.done_by)

    def test_verified_action_is_locked_and_kept(self):
        action = self._action(action_taken='Recooked')
        action.action_done()
        action.verification_note = 'Checked'
        action.action_verify()
        for vals in ({'description': 'x'}, {'action_taken': 'x'}, {'responsible_id': self.qc_user.id}):
            with self.assertRaises(UserError):
                action.write(vals)
        with self.assertRaises(UserError):
            action.unlink()

    def test_only_open_action_can_be_deleted(self):
        self._action().unlink()
        action = self._action(action_taken='x')
        action.action_done()
        with self.assertRaises(UserError):
            action.unlink()

    def test_ncr_cannot_close_with_unverified_action(self):
        action = self._action(action_taken='Recooked')
        with self.assertRaises(UserError):
            self._close_ncr()
        action.action_done()
        with self.assertRaises(UserError):
            self._close_ncr()
        action.verification_note = 'Checked'
        action.action_verify()
        self._close_ncr()
        self.assertEqual(self.ncr.state, 'closed')
        self.assertEqual(self.ncr.hold_id.state, 'closed')
        self.assertEqual(self.lot.fp_open_hold_count, 0)

    def test_food_safety_ncr_needs_an_action_to_close(self):
        with self.assertRaises(UserError) as caught:
            self._close_ncr()
        self.assertIn('at least one verified corrective action', str(caught.exception))

    def test_other_ncr_closes_without_actions_as_before(self):
        ncr = self.env['fp.ncr'].create({'description': 'Packaging damaged', 'source': 'fp_quality'})
        self._close_ncr(ncr)
        self.assertEqual(ncr.state, 'closed')

    def test_closed_ncr_takes_no_new_action(self):
        ncr = self.env['fp.ncr'].create({'description': 'Packaging damaged'})
        self._close_ncr(ncr)
        with self.assertRaises(UserError):
            self._action(ncr_id=ncr.id)

    def test_operator_can_add_and_do_an_action(self):
        action = self.env['fp.corrective.action'].with_user(self.qc_user).create({
            'ncr_id': self.ncr.id, 'description': 'Check probe'})
        action.action_taken = 'Probe checked'
        action.action_done()
        self.assertEqual(action.state, 'done')
        self.assertEqual(self.ncr.state, 'review')

    def test_state_transitions_are_audited(self):
        action = self._action(action_taken='Recooked')
        action.action_done()
        log = self.env['fp.audit.log'].search([
            ('res_model', '=', 'fp.corrective.action'), ('res_id', '=', action.id), ('field_name', '=', 'state')])
        self.assertTrue(log)

    def test_open_actions_from_ncr(self):
        self._action()
        result = self.ncr.action_open_corrective_actions()
        self.assertEqual(result['res_model'], 'fp.corrective.action')
        self.assertEqual(self.env[result['res_model']].search(result['domain']).ncr_id, self.ncr)

    def test_overdue_flag_and_filter(self):
        late = self._action(due_date='2020-01-01')
        fine = self._action(due_date='2999-01-01')
        self.assertTrue(late.overdue)
        self.assertFalse(fine.overdue)
        found = self.env['fp.corrective.action'].search([('overdue', '=', True)])
        self.assertIn(late, found)
        self.assertNotIn(fine, found)
        late.write({'action_taken': 'x'})
        late.action_done()
        self.assertFalse(late.overdue)
