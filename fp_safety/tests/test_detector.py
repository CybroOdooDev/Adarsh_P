# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import tagged

from .common import FpSafetyCommon


@tagged('post_install', '-at_install')
class TestDetectorVerification(FpSafetyCommon):

    def setUp(self):
        super().setUp()
        self.plant = self.env['stock.warehouse'].search([], limit=1)
        self.line = self._make_line('Line 1', plant=self.plant)
        self.operator = self.env['res.users'].create({
            'name': 'Detector Operator',
            'login': 'fp_det_operator',
            'email': 'det_op@example.com',
            'group_ids': [(6, 0, [
                self.env.ref('base.group_user').id,
                self.env.ref('fp_base.group_fp_user').id,
            ])],
        })
        self.detector = self.env['maintenance.equipment'].create({
            'name': 'Line 1 Metal Detector',
            'fp_is_detector': True,
            'fp_detector_type': 'metal_detector',
            'fp_plant_id': self.plant.id,
            'fp_line_id': self.line.id,
            'fp_verification_frequency': 4.0,
            'fp_detector_responsible_id': self.safety_user.id,
            'fp_calibration_required': True,
            'fp_calibration_interval': 90,
            'fp_detector_sample_ids': [
                (0, 0, {
                    'sequence': 10,
                    'name': 'Ferrous 2.0 mm',
                    'contaminant_type': 'ferrous',
                    'specification': '2.0 mm sphere',
                    'expected_result': 'detect_reject',
                    'mandatory': True,
                }),
                (0, 0, {
                    'sequence': 20,
                    'name': 'Stainless 3.0 mm',
                    'contaminant_type': 'stainless',
                    'specification': '3.0 mm sphere',
                    'expected_result': 'detect_reject',
                    'mandatory': True,
                }),
            ],
        })
        self.today = fields.Date.context_today(self.env['fp.calibration'])
        self.env['fp.calibration'].create({
            'equipment_id': self.detector.id,
            'result': 'pass',
            'calibration_date': self.today,
        })
        self.lot = self.env['stock.lot'].create({
            'name': 'LOT-DET-001',
            'product_id': self.food.product_variant_id.id,
        })
        self.manager = self.env['res.users'].create({
            'name': 'Plant Manager', 'login': 'fp_det_manager', 'email': 'det_mgr@example.com',
            'group_ids': [(6, 0, [self.env.ref('fp_base.group_fp_manager').id])],
        })

    def _pass_lines(self, ver, user=None):
        ver.line_ids.with_user(user or self.operator).write({'actual_result': 'detected_rejected'})

    def _fail(self, user=None, **extra):
        ver = self._create_verification(user=user or self.operator, stage='in_process', **extra)
        ver.line_ids[0].with_user(self.operator).write({'actual_result': 'detected_rejected'})
        ver.line_ids[1].with_user(self.operator).write({'actual_result': 'not_detected'})
        ver.with_user(self.operator).action_submit()
        return ver

    def _create_verification(self, user=None, **extra):
        vals = {
            'equipment_id': self.detector.id,
            'product_tmpl_id': self.food.id,
            'lot_id': self.lot.id,
            'stage': 'startup',
            'operator_id': (user or self.operator).id,
            'failsafe_result': 'pass',
        }
        vals.update(extra)
        env = self.env(user=user) if user else self.env
        return env['fp.detector.verification'].create(vals)

    def test_successful_verification_and_two_person_rule(self):
        self.assertEqual(self.detector.fp_detector_state, 'never')
        ver = self._create_verification(user=self.operator)
        self.assertEqual(len(ver.line_ids), 2)

        ver.line_ids.with_user(self.operator).write({'actual_result': 'detected_rejected'})
        ver.with_user(self.operator).action_submit()
        self.assertEqual(ver.state, 'done')
        self.assertEqual(ver.result, 'pass')

        # Operator cannot verify their own check
        with self.assertRaises(UserError):
            ver.with_user(self.operator).action_verify()

        # Food Safety Admin verifies
        ver.with_user(self.safety_user).action_verify()
        self.assertEqual(ver.state, 'verified')
        self.assertEqual(ver.verified_by, self.safety_user)
        self.assertEqual(self.detector.fp_detector_state, 'verified')

    def test_calibration_gate_blocks_uncalibrated_detector(self):
        uncal_det = self.env['maintenance.equipment'].create({
            'name': 'Uncalibrated X-Ray',
            'fp_is_detector': True,
            'fp_detector_type': 'xray',
            'fp_plant_id': self.plant.id,
            'fp_line': 'Line 2',
            'fp_calibration_required': True,
            'fp_calibration_interval': 90,
            'fp_detector_sample_ids': [(0, 0, {
                'name': 'Glass 2.5 mm', 'contaminant_type': 'glass', 'expected_result': 'detect_reject',
            })],
        })
        ver = self.env['fp.detector.verification'].create({
            'equipment_id': uncal_det.id,
            'operator_id': self.operator.id,
        })
        ver.line_ids.write({'actual_result': 'detected_rejected'})
        with self.assertRaises(UserError):
            ver.action_submit()

    def test_failure_hold_ncr_capa_affected_lots_and_controlled_release(self):
        # 1. Initial passing verification
        pass_time = fields.Datetime.now() - timedelta(hours=2)
        ver1 = self._create_verification(user=self.operator, verification_date=pass_time)
        ver1.line_ids.with_user(self.operator).write({'actual_result': 'detected_rejected'})
        ver1.with_user(self.operator).action_submit()
        ver1.with_user(self.safety_user).action_verify()

        # Lot produced after last passing verification
        lot2 = self.env['stock.lot'].create({
            'name': 'LOT-DET-002',
            'product_id': self.food.product_variant_id.id,
        })

        # 2. Failing verification
        ver_fail = self._create_verification(user=self.operator, stage='in_process', lot_id=lot2.id)
        ver_fail.line_ids[0].with_user(self.operator).write({'actual_result': 'detected_rejected'})
        ver_fail.line_ids[1].with_user(self.operator).write({'actual_result': 'not_detected'})
        ver_fail.with_user(self.operator).action_submit()

        self.assertEqual(ver_fail.state, 'failed')
        self.assertEqual(ver_fail.result, 'fail')
        self.assertEqual(self.detector.fp_detector_state, 'failed')
        self.assertTrue(ver_fail.hold_id)
        self.assertEqual(ver_fail.hold_id.reason_id.code, 'detector_failure')
        self.assertTrue(ver_fail.ncr_id)
        self.assertEqual(ver_fail.ncr_id.severity, 'critical')
        self.assertTrue(ver_fail.capa_id)
        self.assertIn(lot2, ver_fail.sudo().affected_lot_ids)

        # 3. Retest submitted while NCR is still open -> cannot verify/release yet
        retest = self._create_verification(user=self.operator, stage='retest', lot_id=lot2.id)
        retest.line_ids.with_user(self.operator).write({'actual_result': 'detected_rejected'})
        retest.with_user(self.operator).action_submit()
        with self.assertRaises(UserError):
            retest.with_user(self.safety_user).action_verify()

        # 4. Close CAPA -> Close NCR -> Verify retest -> Equipment released
        capa = self.env['fp.capa'].browse(ver_fail.capa_id.id)
        capa.write({
            'preventive_action': 'Replaced regulator and added pressure gauge check.',
            'effectiveness_check': '10 consecutive test runs passed.',
        })
        capa.action_start_analysis()
        capa.action_to_actions()
        capa.action_to_verification()
        capa.action_close()
        self.env['fp.ncr'].browse(ver_fail.ncr_id.id).action_close(
            reason='Re-inspected lot2; all packs clean.', hold_decision='release')

        retest.with_user(self.safety_user).action_verify()
        self.assertEqual(retest.state, 'verified')
        self.assertEqual(self.detector.fp_detector_state, 'verified')

    def test_overdue_and_stage_start_gate(self):
        # Satisfy sanitation plan if any, focus on detector gate with dummy record having plant_id & line
        dummy = self.env['fp.sanitation.plan'].create({
            'name': 'Line 1 San', 'plant_id': self.plant.id, 'line_id': self.line.id, 'gate_stage_start': False,
        })
        # Never verified -> stage_start blocked
        with self.assertRaises(UserError):
            self.env['fp.gate'].with_user(self.operator).enforce('stage_start', dummy)

        # Old verified check -> overdue -> still blocked
        old_time = fields.Datetime.now() - timedelta(hours=6)
        ver = self._create_verification(user=self.operator, verification_date=old_time)
        ver.line_ids.with_user(self.operator).write({'actual_result': 'detected_rejected'})
        ver.with_user(self.operator).action_submit()
        ver.with_user(self.safety_user).action_verify()
        self.assertEqual(self.detector.fp_detector_state, 'overdue')
        with self.assertRaises(UserError):
            self.env['fp.gate'].with_user(self.operator).enforce('stage_start', dummy)

        # Fresh verified check -> stage_start passes
        ver2 = self._create_verification(user=self.operator)
        ver2.line_ids.with_user(self.operator).write({'actual_result': 'detected_rejected'})
        ver2.with_user(self.operator).action_submit()
        ver2.with_user(self.safety_user).action_verify()
        res = self.env['fp.gate'].with_user(self.operator).enforce('stage_start', dummy)
        self.assertTrue(res['passed'])

    def test_immutability_and_unauthorized_delete(self):
        ver = self._create_verification(user=self.operator)
        ver.line_ids.with_user(self.operator).write({'actual_result': 'detected_rejected'})
        ver.with_user(self.operator).action_submit()

        with self.assertRaises(UserError):
            ver.with_user(self.operator).write({'stage': 'changeover'})
        with self.assertRaises(AccessError):
            ver.with_user(self.operator).unlink()
        with self.assertRaises(UserError):
            ver.with_user(self.safety_user).unlink()


    # ----- added: validations, failure scenarios, security, integrity -----

    def test_samples_copied_with_test_position(self):
        self.detector.fp_detector_sample_ids[0].test_position = 'leading'
        ver = self._create_verification(user=self.operator)
        self.assertEqual(ver.line_ids.sorted('sequence')[0].test_position, 'leading')
        self.assertTrue(ver.failsafe_required)

    def test_failsafe_check_not_required_on_submit(self):
        ver = self._create_verification(user=self.operator, failsafe_result=False)
        self._pass_lines(ver)
        ver.with_user(self.operator).action_submit()
        self.assertEqual(ver.state, 'done')
        self.assertEqual(ver.result, 'pass')

    def test_failsafe_failure_fails_verification_even_if_samples_pass(self):
        ver = self._create_verification(user=self.operator, failsafe_result='fail')
        self._pass_lines(ver)
        ver.with_user(self.operator).action_submit()
        self.assertEqual(ver.result, 'fail')
        self.assertEqual(ver.state, 'failed')
        self.assertTrue(ver.hold_id and ver.ncr_id and ver.capa_id)
        self.assertIn('fail-safe', ver.ncr_id.description)

    def test_failsafe_not_required_for_checkweigher(self):
        self.detector.fp_detector_type = 'checkweigher'
        ver = self._create_verification(user=self.operator, failsafe_result=False)
        self.assertFalse(ver.failsafe_required)
        self._pass_lines(ver)
        ver.with_user(self.operator).action_submit()
        self.assertEqual(ver.state, 'done')

    def test_every_mandatory_approved_sample_must_be_challenged(self):
        ver = self._create_verification(user=self.operator)
        ver.line_ids.sorted('sequence')[1].with_user(self.safety_user).unlink()
        self._pass_lines(ver)
        with self.assertRaises(UserError):
            ver.with_user(self.operator).action_submit()

    def test_detector_without_approved_samples_cannot_be_verified(self):
        bare = self.env['maintenance.equipment'].create({
            'name': 'Unconfigured detector', 'fp_is_detector': True, 'fp_plant_id': self.plant.id})
        ver = self.env['fp.detector.verification'].create({
            'equipment_id': bare.id, 'operator_id': self.operator.id, 'failsafe_result': 'pass',
            'line_ids': [(0, 0, {'name': 'Ad-hoc piece', 'actual_result': 'detected_rejected'})],
        })
        with self.assertRaises(UserError):
            ver.action_submit()

    def test_next_check_after_failure_must_be_retest(self):
        self._fail()
        normal = self._create_verification(user=self.operator, stage='startup')
        self._pass_lines(normal)
        with self.assertRaises(UserError):
            normal.with_user(self.operator).action_submit()
        retest = self._create_verification(user=self.operator, stage='retest')
        self._pass_lines(retest)
        retest.with_user(self.operator).action_submit()
        self.assertEqual(retest.state, 'done')

    def test_submitter_cannot_verify_even_if_operator_differs(self):
        ver = self._create_verification(user=self.safety_user, operator_id=self.operator.id)
        self._pass_lines(ver, user=self.safety_user)
        ver.with_user(self.safety_user).action_submit()
        self.assertEqual(ver.submitted_by, self.safety_user)
        with self.assertRaises(UserError):
            ver.with_user(self.safety_user).action_verify()
        ver.with_user(self.manager).action_verify()
        self.assertEqual(ver.state, 'verified')

    def test_plain_user_cannot_verify(self):
        other = self.env['res.users'].create({
            'name': 'Other operator', 'login': 'fp_det_other', 'email': 'det_other@example.com',
            'group_ids': [(6, 0, [self.env.ref('fp_base.group_fp_user').id])],
        })
        ver = self._create_verification(user=self.operator)
        self._pass_lines(ver)
        ver.with_user(self.operator).action_submit()
        with self.assertRaises(UserError):
            ver.with_user(other).action_verify()

    def test_sample_lines_locked_after_submission(self):
        ver = self._create_verification(user=self.operator)
        self._pass_lines(ver)
        ver.with_user(self.operator).action_submit()
        with self.assertRaises(UserError):
            self.env['fp.detector.verification.line'].with_user(self.operator).create({
                'verification_id': ver.id, 'name': 'Late piece', 'actual_result': 'detected_rejected'})
        with self.assertRaises(UserError):
            ver.line_ids[0].with_user(self.operator).write({'actual_result': 'not_detected'})
        with self.assertRaises(UserError):
            ver.line_ids[0].unlink()
        with self.assertRaises(UserError):
            ver.with_user(self.operator).write({'failsafe_result': 'fail'})

    def test_future_date_and_wrong_lot_are_refused(self):
        with self.assertRaises(ValidationError):
            self._create_verification(verification_date=fields.Datetime.now() + timedelta(hours=2))
        other_food = self.env['product.template'].create({'name': 'Cooked beef', 'fp_is_food': True})
        with self.assertRaises(ValidationError):
            self._create_verification(product_tmpl_id=other_food.id)

    def test_failed_detector_cannot_be_unflagged(self):
        self._fail()
        self.assertEqual(self.detector.fp_detector_state, 'failed')
        with self.assertRaises(UserError):
            self.detector.write({'fp_is_detector': False})
        with self.assertRaises(ValidationError):
            self.detector.write({'fp_verification_frequency': 0})

    def test_hold_affected_lots_restricted_and_idempotent(self):
        ver = self._fail()
        # Editing the lot bracket from the form needs read access to lots (Inventory / User).
        qa = self.env['res.users'].create({
            'name': 'QA with stock', 'login': 'fp_det_qa', 'email': 'det_qa@example.com',
            'group_ids': [(6, 0, [self.env.ref('fp_safety.group_fp_food_safety').id,
                                  self.env.ref('stock.group_stock_user').id])],
        })
        lot_b = self.env['stock.lot'].create({'name': 'LOT-DET-B', 'product_id': self.food.product_variant_id.id})
        with self.assertRaises(UserError):
            ver.with_user(self.operator).write({'affected_lot_ids': [(4, lot_b.id)]})
        ver.with_user(qa).write({'affected_lot_ids': [(4, lot_b.id)]})
        with self.assertRaises(UserError):
            ver.with_user(self.operator).action_hold_affected_lots()
        ver.with_user(qa).action_hold_affected_lots()
        held = lot_b.fp_hold_ids.filtered(lambda h: h.state == 'open' and h.reason_id.code == 'detector_failure')
        self.assertEqual(len(held), 1)
        ver.with_user(qa).action_hold_affected_lots()
        held = lot_b.fp_hold_ids.filtered(lambda h: h.state == 'open' and h.reason_id.code == 'detector_failure')
        self.assertEqual(len(held), 1, "A lot already on detector hold is not held twice.")

    def test_failure_without_lot_holds_the_verification(self):
        ver = self._fail(lot_id=False)
        self.assertEqual(ver.hold_id.target_model, 'fp.detector.verification')
        self.assertEqual(ver.hold_id.target_res_id, ver.id)
        self.assertEqual(ver.ncr_id.source_model, 'fp.detector.verification')
        self.assertEqual(ver.ncr_id.state, 'review')
        self.assertEqual(ver.capa_id.responsible_id, self.safety_user)

    def test_overdue_cron_alerts_once(self):
        old = self._create_verification(user=self.operator, verification_date=fields.Datetime.now() - timedelta(hours=6))
        self._pass_lines(old)
        old.with_user(self.operator).action_submit()
        old.with_user(self.safety_user).action_verify()
        self.env['maintenance.equipment']._cron_fp_detector_overdue_alerts()
        self.assertTrue(self.detector.fp_detector_overdue_alerted)
        fresh = self._create_verification(user=self.operator)
        self._pass_lines(fresh)
        fresh.with_user(self.operator).action_submit()
        fresh.with_user(self.safety_user).action_verify()
        self.assertFalse(self.detector.fp_detector_overdue_alerted)

    def test_non_detector_equipment_rejected_on_verification(self):
        plain_eq = self.env['maintenance.equipment'].create({'name': 'Conveyor Motor', 'fp_is_detector': False})
        with self.assertRaises(ValidationError):
            self.env['fp.detector.verification'].create({'equipment_id': plain_eq.id})
