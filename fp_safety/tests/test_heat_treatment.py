# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import tagged

from .common import FpSafetyCommon


@tagged('post_install', '-at_install')
class TestHeatTreatment(FpSafetyCommon):

    def setUp(self):
        super().setUp()
        self.plant = self.env['stock.warehouse'].search([], limit=1)
        self.operator = self.env['res.users'].create({
            'name': 'Thermal Operator',
            'login': 'fp_heat_operator',
            'email': 'heat_op@example.com',
            'group_ids': [(6, 0, [
                self.env.ref('base.group_user').id,
                self.env.ref('fp_base.group_fp_user').id,
            ])],
        })
        self.supervisor = self.env['res.users'].create({
            'name': 'Thermal Supervisor',
            'login': 'fp_heat_supervisor',
            'email': 'heat_sup@example.com',
            'group_ids': [(6, 0, [
                self.env.ref('base.group_user').id,
                self.env.ref('fp_base.group_fp_user').id,
            ])],
        })
        self.oven = self.env['maintenance.equipment'].create({
            'name': 'Steam Cooking Oven #1',
            'fp_plant_id': self.plant.id,
        })
        self.probe = self.env['maintenance.equipment'].create({
            'name': 'Core RTD Probe #1',
            'fp_plant_id': self.plant.id,
            'fp_calibration_required': True,
            'fp_calibration_interval': 90,
        })
        self.today = fields.Date.context_today(self.env['fp.calibration'])
        self.env['fp.calibration'].create({
            'equipment_id': self.probe.id,
            'result': 'pass',
            'calibration_date': self.today,
        })
        self.process = self.env['fp.heat.treatment.process'].create({
            'name': 'RTE Chicken Thermal Cook',
            'code': 'HT-TEST-CHK-01',
            'treatment_type': 'cooking',
            'plant_id': self.plant.id,
            'line': 'Line Thermal 1',
            'product_tmpl_ids': [(6, 0, [self.food.id])],
            'min_temp': 75.0,
            'has_max_temp': True,
            'max_temp': 95.0,
            'min_holding_minutes': 15.0,
            'min_readings_required': 3,
            'equipment_id': self.oven.id,
            'measurement_device_id': self.probe.id,
            'supervisor_id': self.supervisor.id,
        })
        self.lot = self.env['stock.lot'].create({
            'name': 'LOT-HT-001',
            'product_id': self.food.product_variant_id.id,
        })

    def _create_record(self, user=None, **extra):
        t0 = fields.Datetime.now() - timedelta(minutes=20)
        vals = {
            'process_id': self.process.id,
            'product_tmpl_id': self.food.id,
            'lot_id': self.lot.id,
            'production_ref': 'MO/2026/001',
            'start_time': t0,
            'operator_id': (user or self.operator).id,
        }
        vals.update(extra)
        env = self.env(user=user) if user else self.env
        return env['fp.heat.treatment.record'].create(vals)

    def _add_readings(self, rec, temps, user=None, offsets=None, phase='holding'):
        """Holding readings default to 2, 10, 18 ... minutes after start: 8 min apart, within
        the 15 min monitoring interval, and spanning 16 min for three readings."""
        t0 = rec.start_time
        env = self.env(user=user) if user else self.env
        offsets = offsets or [2 + idx * 8 for idx in range(len(temps))]
        for offset, temp in zip(offsets, temps):
            env['fp.heat.treatment.reading'].create({
                'record_id': rec.id,
                'reading_time': t0 + timedelta(minutes=offset),
                'temperature_display': temp,
                'stage_phase': phase,
            })

    def _run(self, temps, user=None, **extra):
        rec = self._create_record(user=user or self.operator, **extra)
        rec.with_user(user or self.operator).action_start()
        self._add_readings(rec, temps, user=user or self.operator)
        rec.with_user(user or self.operator).write({'end_time': rec.start_time + timedelta(minutes=20)})
        rec.with_user(user or self.operator).action_complete()
        return rec

    def test_successful_workflow_and_approval(self):
        rec = self._create_record(user=self.operator)
        rec.with_user(self.operator).action_start()
        self.assertEqual(rec.state, 'in_progress')

        self._add_readings(rec, [76.0, 78.5, 79.0], user=self.operator)
        rec.with_user(self.operator).write({'end_time': rec.start_time + timedelta(minutes=20)})
        rec.with_user(self.operator).action_complete()

        self.assertEqual(rec.state, 'completed')
        self.assertEqual(rec.validation_result, 'pass')

        # Operator cannot verify own completed run
        with self.assertRaises(UserError):
            rec.with_user(self.operator).action_submit_review()

        rec.with_user(self.supervisor).action_submit_review()
        self.assertEqual(rec.state, 'under_review')

        # Plain supervisor cannot QA approve
        with self.assertRaises(UserError):
            rec.with_user(self.supervisor).action_approve()

        rec.with_user(self.safety_user).action_approve()
        self.assertEqual(rec.state, 'approved')
        self.assertEqual(rec.qa_approved_by, self.safety_user)

    def test_temperature_dip_fails_even_if_final_reading_passes(self):
        rec = self._create_record(user=self.operator)
        rec.with_user(self.operator).action_start()
        # Middle reading dips below 75.0 C even though final reading is 78.0 C
        self._add_readings(rec, [76.5, 71.0, 78.0], user=self.operator)
        rec.with_user(self.operator).write({'end_time': rec.start_time + timedelta(minutes=20)})
        rec.with_user(self.operator).action_complete()

        self.assertEqual(rec.state, 'failed')
        self.assertEqual(rec.validation_result, 'fail')
        self.assertTrue(rec.hold_id)
        self.assertEqual(rec.hold_id.reason_id.code, 'lethality_deviation')
        self.assertTrue(rec.ncr_id)
        self.assertEqual(rec.ncr_id.severity, 'critical')
        self.assertTrue(rec.capa_id)

    def test_max_temp_exceeded_insufficient_holding_and_missing_readings(self):
        # 1. Insufficient holding time (10 min < 15 min)
        rec1 = self._create_record(user=self.operator)
        rec1.with_user(self.operator).action_start()
        self._add_readings(rec1, [77.0, 78.0, 79.0], user=self.operator, offsets=[2, 5, 8])
        rec1.with_user(self.operator).write({'end_time': rec1.start_time + timedelta(minutes=10)})
        rec1.with_user(self.operator).action_complete()
        self.assertEqual(rec1.state, 'failed')
        self.assertIn('Holding duration', rec1.validation_summary)

        # 2. Missing readings (2 < 3 required) & max temp exceeded (98.0 > 95.0)
        rec2 = self._create_record(user=self.operator)
        rec2.with_user(self.operator).action_start()
        self._add_readings(rec2, [77.0, 98.0], user=self.operator)
        rec2.with_user(self.operator).write({'end_time': rec2.start_time + timedelta(minutes=20)})
        rec2.with_user(self.operator).action_complete()
        self.assertEqual(rec2.state, 'failed')
        self.assertIn('at least 3 required', rec2.validation_summary)
        self.assertIn('exceeded maximum', rec2.validation_summary)

    def test_calibration_gate_blocks_start(self):
        uncal_probe = self.env['maintenance.equipment'].create({
            'name': 'Uncalibrated Probe',
            'fp_plant_id': self.plant.id,
            'fp_calibration_required': True,
            'fp_calibration_interval': 90,
        })
        rec = self._create_record(user=self.operator, measurement_device_id=uncal_probe.id)
        with self.assertRaises(UserError):
            rec.with_user(self.operator).action_start()

    def test_rejection_immutability_and_reprocessing_capa_workflow(self):
        rec = self._create_record(user=self.operator)
        rec.with_user(self.operator).action_start()
        self._add_readings(rec, [76.0, 77.0, 78.0], user=self.operator)
        rec.with_user(self.operator).write({'end_time': rec.start_time + timedelta(minutes=20)})
        rec.with_user(self.operator).action_complete()

        # Immutability after completion
        with self.assertRaises(UserError):
            rec.with_user(self.operator).write({'production_ref': 'TAMPERED'})
        with self.assertRaises(AccessError):
            rec.with_user(self.operator).unlink()
        with self.assertRaises(UserError):
            rec.with_user(self.safety_user).unlink()

        # Reject without reason -> error; reject with reason -> failed + NCR/CAPA
        with self.assertRaises(UserError):
            rec.with_user(self.safety_user).action_reject()
        rec.with_user(self.safety_user).action_reject(reason='Chart recorder calibration drift noticed.')
        self.assertEqual(rec.state, 'failed')
        self.assertTrue(rec.ncr_id)
        self.assertTrue(rec.capa_id)

        # Close CAPA and NCR, then reprocess lot
        capa = self.env['fp.capa'].browse(rec.capa_id.id)
        capa.write({
            'preventive_action': 'Replaced steam trap and added pre-run check.',
            'effectiveness_check': 'Verified 3 consecutive runs within 76-82 C.',
        })
        capa.action_start_analysis()
        capa.action_to_actions()
        capa.action_to_verification()
        capa.action_close()
        self.env['fp.ncr'].browse(rec.ncr_id.id).action_close(
            reason='Batch approved for reprocessing.', hold_decision='release')

        reproc = self._create_record(user=self.operator, reprocess_of_id=rec.id)
        reproc.with_user(self.operator).action_start()
        self._add_readings(reproc, [77.0, 78.0, 79.0], user=self.operator)
        reproc.with_user(self.operator).write({'end_time': reproc.start_time + timedelta(minutes=20)})
        reproc.with_user(self.operator).action_complete()
        reproc.with_user(self.supervisor).action_submit_review()
        reproc.with_user(self.safety_user).action_approve()
        self.assertEqual(reproc.state, 'approved')


    # ----- added: profile evaluation, validations, security, integrity -----

    def test_holding_time_comes_from_holding_readings(self):
        rec = self._run([76.0, 78.5, 79.0])
        self.assertAlmostEqual(rec.holding_minutes, 16.0, places=2)
        self.assertAlmostEqual(rec.cycle_minutes, 20.0, places=2)
        with self.assertRaises(UserError):
            rec.write({'holding_minutes': 30.0})

    def test_come_up_and_cooling_below_limit_do_not_fail(self):
        rec = self._create_record(user=self.operator)
        rec.with_user(self.operator).action_start()
        self._add_readings(rec, [40.0, 65.0], user=self.operator, offsets=[0, 1], phase='heating')
        self._add_readings(rec, [76.0, 78.0, 79.0], user=self.operator)
        self._add_readings(rec, [50.0], user=self.operator, offsets=[19], phase='cooling')
        rec.with_user(self.operator).write({'end_time': rec.start_time + timedelta(minutes=20)})
        self.assertTrue(all(rec.reading_ids.mapped('within_limit')))
        rec.with_user(self.operator).action_complete()
        self.assertEqual(rec.state, 'completed', rec.validation_summary)

    def test_monitoring_gap_fails_the_run(self):
        rec = self._create_record(user=self.operator)
        rec.with_user(self.operator).action_start()
        self._add_readings(rec, [76.0, 77.0, 78.0], user=self.operator, offsets=[1, 2, 19])
        rec.with_user(self.operator).write({'end_time': rec.start_time + timedelta(minutes=20)})
        rec.with_user(self.operator).action_complete()
        self.assertEqual(rec.state, 'failed')
        self.assertIn('Monitoring gap', rec.validation_summary)

    def test_reading_outside_cycle_window_fails(self):
        rec = self._create_record(user=self.operator)
        rec.with_user(self.operator).action_start()
        self._add_readings(rec, [76.0, 77.0, 78.0], user=self.operator)
        rec.with_user(self.operator).write({'end_time': rec.start_time + timedelta(minutes=12)})
        rec.with_user(self.operator).action_complete()
        self.assertEqual(rec.state, 'failed')
        self.assertIn('outside the cycle', rec.validation_summary)

    def test_record_validations(self):
        other_food = self.env['product.template'].create({'name': 'Raw beef', 'fp_is_food': True})
        with self.assertRaises(ValidationError):
            self._create_record(product_tmpl_id=other_food.id, lot_id=False)
        other_lot = self.env['stock.lot'].create({
            'name': 'LOT-OTHER', 'product_id': other_food.product_variant_id.id})
        with self.assertRaises(ValidationError):
            self._create_record(lot_id=other_lot.id)
        rec = self._create_record()
        with self.assertRaises(ValidationError):
            rec.write({'end_time': rec.start_time - timedelta(minutes=1)})
        with self.assertRaises(ValidationError):
            self._create_record(start_time=fields.Datetime.now() + timedelta(hours=1))
        with self.assertRaises(ValidationError):
            self._create_record(reprocess_of_id=rec.id)  # not a failed run

    def test_future_reading_refused_and_readings_locked_after_completion(self):
        rec = self._create_record(user=self.operator)
        rec.with_user(self.operator).action_start()
        with self.assertRaises(ValidationError):
            self._add_readings(rec, [80.0], user=self.operator, offsets=[120])
        self._add_readings(rec, [76.0, 77.0, 78.0], user=self.operator)
        rec.with_user(self.operator).write({'end_time': rec.start_time + timedelta(minutes=20)})
        rec.with_user(self.operator).action_complete()
        with self.assertRaises(UserError):
            self._add_readings(rec, [90.0], user=self.operator, offsets=[19])
        with self.assertRaises(UserError):
            rec.reading_ids[0].with_user(self.operator).write({'temperature_display': 99.0})
        with self.assertRaises(UserError):
            rec.reading_ids[0].unlink()

    def test_start_requires_controlled_device_and_authorized_operator(self):
        rec = self._create_record(user=self.operator, measurement_device_id=False)
        rec.measurement_device_id = False
        with self.assertRaises(UserError):
            rec.with_user(self.operator).action_start()
        uncontrolled = self.env['maintenance.equipment'].create({'name': 'Kitchen thermometer'})
        rec.measurement_device_id = uncontrolled
        with self.assertRaises(UserError):
            rec.with_user(self.operator).action_start()
        rec.measurement_device_id = self.probe
        self.process.operator_ids = self.supervisor
        with self.assertRaises(UserError):
            rec.with_user(self.operator).action_start()
        self.process.operator_ids = self.operator
        rec.with_user(self.operator).action_start()
        self.assertEqual(rec.state, 'in_progress')

    def test_archived_process_cannot_run(self):
        rec = self._create_record(user=self.operator)
        self.process.active = False
        with self.assertRaises(UserError):
            rec.with_user(self.operator).action_start()

    def test_review_and_approval_separation_of_duties(self):
        other = self.env['res.users'].create({
            'name': 'Other operator', 'login': 'fp_heat_other', 'email': 'heat_other@example.com',
            'group_ids': [(6, 0, [self.env.ref('fp_base.group_fp_user').id])],
        })
        rec = self._run([76.0, 78.0, 79.0])
        with self.assertRaises(UserError):
            rec.with_user(other).action_submit_review()  # not the process supervisor
        rec.with_user(self.supervisor).action_submit_review()
        self.assertEqual(rec.state, 'under_review')

        # A QA admin who operated the run cannot approve it.
        rec2 = self._run([76.0, 78.0, 79.0], user=self.safety_user)
        rec2.with_user(self.supervisor).action_submit_review()
        with self.assertRaises(UserError):
            rec2.with_user(self.safety_user).action_approve()

    def test_process_criteria_locked_while_runs_open(self):
        rec = self._create_record(user=self.operator)
        self.process.min_temp = 74.0  # draft run: allowed
        rec.with_user(self.operator).action_start()
        with self.assertRaises(UserError):
            self.process.min_temp = 70.0
        self.process.name = 'Renamed process'  # non-critical field stays editable
        with self.assertRaises(ValidationError):
            self.env['fp.heat.treatment.process'].create({
                'name': 'Bad', 'code': 'HT-BAD', 'min_temp': 80.0, 'has_max_temp': True, 'max_temp': 70.0})
        with self.assertRaises(ValidationError):
            self.env['fp.heat.treatment.process'].create({
                'name': 'Bad2', 'code': 'HT-BAD2', 'min_readings_required': 1})

    def test_failure_raises_single_hold_ncr_capa_and_alert(self):
        rec = self._run([76.5, 71.0, 78.0])
        self.assertEqual(rec.state, 'failed')
        self.assertEqual(rec.hold_id.lot_id, self.lot)
        self.assertEqual(rec.ncr_id.source_model, 'fp.heat.treatment.record')
        self.assertEqual(rec.ncr_id.source_res_id, rec.id)
        self.assertEqual(rec.capa_id.ncr_id, rec.ncr_id)
        self.assertEqual(rec.capa_id.responsible_id, self.supervisor)
        holds_before = self.env['fp.hold'].search_count([('lot_id', '=', self.lot.id)])
        rec._fp_handle_failure('again')
        self.assertEqual(self.env['fp.hold'].search_count([('lot_id', '=', self.lot.id)]), holds_before)
        with self.assertRaises(UserError):
            rec.with_user(self.safety_user).action_approve()

    def test_empty_readings_blocked_and_live_validation_ux(self):
        rec = self._create_record(user=self.operator)
        rec.with_user(self.operator).action_start()
        with self.assertRaises(UserError):
            rec.with_user(self.operator).action_complete()
        self.assertFalse(rec.live_validation_ready)
        self.assertIn('holding reading(s)', rec.live_validation_message)

        self._add_readings(rec, [76.0, 77.0, 78.0], user=self.operator)
        rec.with_user(self.operator).write({'end_time': rec.start_time + timedelta(minutes=20)})
        self.assertTrue(rec.live_validation_ready, rec.live_validation_message)

    def test_reprocess_action_prefills_from_failed_run(self):
        failed_rec = self._run([76.5, 71.0, 78.0])
        self.assertEqual(failed_rec.state, 'failed')
        action = failed_rec.action_create_reprocess()
        ctx = action['context']
        self.assertEqual(ctx['default_reprocess_of_id'], failed_rec.id)
        self.assertEqual(ctx['default_process_id'], failed_rec.process_id.id)
        self.assertEqual(ctx['default_lot_id'], failed_rec.lot_id.id)
