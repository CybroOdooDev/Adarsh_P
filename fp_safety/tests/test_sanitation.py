# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo.exceptions import UserError
from odoo.tests import Form, tagged

from .common import FpSafetyCommon


@tagged('post_install', '-at_install')
class TestSanitation(FpSafetyCommon):

    def setUp(self):
        super().setUp()
        self.plant = self.env['stock.warehouse'].search([], limit=1)
        self.plan = self.env['fp.sanitation.plan'].create({
            'name': 'Line 1 cleaning', 'plant_id': self.plant.id, 'line_id': self._make_line('L1', plant=self.plant).id, 'validity_hours': 12,
            'atp_required': True, 'atp_limit': 30.0,
            'step_ids': [(0, 0, {'name': 'Rinse'}), (0, 0, {'name': 'Foam', 'mandatory': False})],
        })

    def _start(self):
        return self.env['fp.sanitation.log'].create({'plan_id': self.plan.id})

    def _tick(self, log):
        log.line_ids.filtered('mandatory').write({'done': True})

    def test_checklist_copied(self):
        log = self._start()
        self.assertEqual(log.line_ids.mapped('name'), ['Rinse', 'Foam'])
        self.assertEqual(self.plan.readiness, 'not_ready')

    def test_cannot_complete_with_open_mandatory_step(self):
        log = self._start()
        with self.assertRaises(UserError):
            log.action_done()

    def test_swab_above_limit_fails(self):
        log = self._start()
        self._tick(log)
        log.atp_result = 80.0
        log.action_done()
        self.assertEqual(log.state, 'failed')
        self.assertEqual(self.plan.readiness, 'failed')

    def test_start_cleaning_creates_record_with_checklist(self):
        action = self.plan.action_new_log()
        log = self.env['fp.sanitation.log'].browse(action['res_id'])
        self.assertTrue(log.exists())
        self.assertEqual(log.state, 'draft')
        self.assertEqual(log.line_ids.mapped('name'), ['Rinse', 'Foam'])

    def test_admin_verifies_and_line_becomes_ready(self):
        log = self._start()
        self._tick(log)
        log.atp_result = 10.0
        log.action_done()
        self.assertEqual(log.state, 'done')
        with self.assertRaises(UserError):
            log.with_user(self.qc_user).action_verify()  # neither the cleaner nor an admin
        log.with_user(self.safety_user).action_verify()
        self.assertEqual(log.state, 'verified')
        self.assertTrue(log.valid_until)
        self.assertEqual(self.plan.readiness, 'ready')

    def test_cleaner_can_verify_own_cleaning(self):
        log = self.env['fp.sanitation.log'].with_user(self.qc_user).create({
            'plan_id': self.plan.id, 'performed_by': self.qc_user.id})
        self._tick(log)
        log.atp_result = 10.0
        log.action_done()
        log.with_user(self.qc_user).action_verify()
        self.assertEqual(log.state, 'verified')

    def test_done_cleaning_is_locked(self):
        log = self._start()
        self._tick(log)
        log.atp_result = 10.0
        log.action_done()
        with self.assertRaises(UserError):
            log.atp_result = 1.0
        with self.assertRaises(UserError):
            log.line_ids[0].done = False

    def test_gate_blocks_stage_start_until_ready(self):
        rule = self.env['fp.gate.check']
        record = self.env['fp.sanitation.log'].new({'plan_id': self.plan.id})  # has plant_id and line
        failures = rule._fp_gate_rules('stage_start', record)
        self.assertIn('line_not_ready', [code for code, _msg in failures])
        log = self._start()
        self._tick(log)
        log.atp_result = 10.0
        log.action_done()
        log.with_user(self.safety_user).action_verify()
        failures = rule._fp_gate_rules('stage_start', record)
        self.assertNotIn('line_not_ready', [code for code, _msg in failures])

    def test_form_shows_checklist_on_plan_pick(self):
        form = Form(self.env['fp.sanitation.log'])
        form.plan_id = self.plan
        self.assertEqual(len(form.line_ids), 2)
        log = form.save()
        self.assertEqual(log.line_ids.mapped('name'), ['Rinse', 'Foam'])
