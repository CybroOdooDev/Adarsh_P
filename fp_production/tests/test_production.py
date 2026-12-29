# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from freezegun import freeze_time

from odoo.exceptions import AccessError, UserError
from odoo.tests import Form, tagged

from odoo.addons.fp_recipe.tests.common import FpRecipeCommon


@tagged('post_install', '-at_install')
class TestFoodProduction(FpRecipeCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # line sanitation (fp_safety) and weigh-up are tested on their own: the other tests run with them off
        cls.sanitation_group = cls.env.ref('fp_safety.group_fp_safety_sanitation', raise_if_not_found=False)
        if cls.sanitation_group:
            cls.env.ref('base.group_user').sudo().implied_ids -= cls.sanitation_group
        cls.weigh_group = cls.env.ref('fp_production.group_fp_weigh_dispense', raise_if_not_found=False)
        if cls.weigh_group:
            cls.env.ref('base.group_user').sudo().implied_ids -= cls.weigh_group
        # the allergen changeover is checked only with Recipes and formulation and Allergen roll-up on
        cls.allergen_group = cls.env.ref('fp_recipe.group_fp_recipe_allergen')
        cls.env.ref('base.group_user').sudo().implied_ids |= (
            cls.env.ref('fp_recipe.group_fp_recipe') | cls.allergen_group)
        cls.operator = cls.env['res.users'].create({
            'name': 'Operator', 'login': 'fp_prod_operator', 'email': 'operator@example.com',
            'group_ids': [(6, 0, [cls.env.ref('fp_base.group_fp_user').id])],
        })
        cls.fp_manager = cls.env['res.users'].create({
            'name': 'FP Manager', 'login': 'fp_prod_manager', 'email': 'fpm@example.com',
            'group_ids': [(6, 0, [cls.env.ref('fp_base.group_fp_manager').id])],
        })
        cls.temperature = cls.env.ref('fp_base.qc_temperature')
        cls.analyst = cls.env['res.users'].create({
            'name': 'Analyst', 'login': 'fp_prod_analyst', 'email': 'analyst@example.com',
            'group_ids': [(6, 0, [cls.env.ref('fp_base.group_fp_qc').id, cls.env.ref('stock.group_stock_user').id])],
        })
        cls.plant = cls.env['stock.warehouse'].search([('company_id', '=', cls.env.company.id)], limit=1)
        cls.area = cls.env['fp.production.area'].create({'name': 'Bakery', 'plant_id': cls.plant.id})
        cls.line1, cls.line2, cls.line3 = cls.env['mrp.workcenter'].create([
            {'name': f'Line {n}', 'area_id': cls.area.id, 'plant_id': cls.plant.id} for n in (1, 2, 3)])
        cls.finished_template = cls.env['fp.quality.test.template'].create({
            'name': 'Biscuit finished', 'check_type': 'finished', 'product_id': cls.finished_product.id,
            'blocking': False,
            'line_ids': [(0, 0, {'name': 'Moisture', 'test_type': 'numeric', 'unit': '%',
                                 'has_min': True, 'min_value': 2.0, 'has_max': True, 'max_value': 4.0})],
        })

    def _active_version(self):
        recipe, version = self._create_basic_recipe_version()
        # Mixing: temperature 60-70 C; Cooking: temperature, pH and Brix without limits
        mixing = version.stage_ids.sorted('sequence')[0]
        mixing.fp_stage_parameter_ids.filtered(lambda p: p.parameter_id == self.temperature).write(
            {'min_value': 60.0, 'max_value': 70.0})
        version.with_user(self.rnd_user).action_move_to_trial()
        version.with_user(self.qa_user).action_approve('Trial passed')
        version.with_user(self.qa_user).action_activate('Release to production')
        return recipe, version

    def _order(self, product=None, version=None, **extra):
        if not version:
            _recipe, version = self._active_version()
        vals = {'product_id': (product or self.finished_product).id, 'bom_id': version.bom_id.id,
                'product_qty': 250.0}
        vals.update(extra)
        return self.env['mrp.production'].create(vals)

    def _other_product_version(self):
        other = self.env['product.product'].create({
            'name': 'Plain Cracker', 'is_storable': True, 'tracking': 'lot', 'uom_id': self.kg_uom.id,
            'fp_is_food': True})
        self.env['fp.quality.test.template'].create({
            'name': 'Cracker finished', 'check_type': 'finished', 'product_id': other.id,
            'line_ids': [(0, 0, {'name': 'Moisture', 'test_type': 'numeric', 'has_min': True, 'min_value': 1.0,
                                 'has_max': True, 'max_value': 5.0})]})
        _recipe, version = self._create_basic_recipe_version(product=other)
        version.with_user(self.rnd_user).action_move_to_trial()
        version.with_user(self.qa_user).action_approve('Trial passed')
        version.with_user(self.qa_user).action_activate('Release')
        return other, version

    def _read(self, stage, value, param=None, confirm=True):
        param = param or stage.parameter_ids[:1]
        reading = self.env['fp.process.reading'].with_user(self.operator).create(
            {'stage_id': stage.id, 'stage_parameter_id': param.id, 'value': value})
        if confirm:
            reading.action_confirm()
        return reading

    def _read_all(self, stage, value):
        for param in stage.parameter_ids:
            self._read(stage, value, param)

    def _run_all_stages(self, order):
        for stage in order.fp_stage_ids.sorted('sequence'):
            stage.with_user(self.operator).action_start()
            for param in stage.parameter_ids:
                self._read(stage, 65.0 if param.min_value else 5.0, param)
            self._complete(stage)

    def _complete(self, stage, output=None):
        """Complete a stage as the operator; a running stage without output gets its expected output."""
        if stage.state == 'in_progress' and not stage.output_qty:
            stage.with_user(self.operator).write({'output_qty': output or stage.expected_qty or stage.input_qty})
        return stage.with_user(self.operator).action_complete()

    def _record_qc(self, check, value):
        check = check.with_user(self.analyst)
        check.line_ids.write({'measured_value': value})
        check.action_validate()

    # ------------------------------------------------------------------
    # Manufacturing order with process stages
    # ------------------------------------------------------------------
    def test_confirm_creates_the_batch_and_the_stages(self):
        order = self._order(fp_workcenter_id=self.line1.id, fp_shift='morning')
        self.assertEqual(order.fp_recipe_version_id.state, 'active', "fp_recipe takes the version from the BoM")
        self.assertFalse(order.fp_stage_ids)
        order.action_confirm()
        self.assertEqual(order.state, 'confirmed')
        self.assertEqual(len(order.lot_producing_ids), 1, "the batch lot is created at confirmation")
        self.assertEqual(order.fp_lot_id, order.lot_producing_ids)
        stages = order.fp_stage_ids.sorted('sequence')
        self.assertEqual(stages.mapped('name'), order.fp_recipe_version_id.stage_ids.sorted('sequence').mapped('name'))
        self.assertEqual(stages.mapped('operation_id'), order.bom_id.operation_ids.sorted('sequence'))
        self.assertEqual(stages.workcenter_id, self.line1, "the stages run on the order's line")
        self.assertEqual(order.fp_plant_id, order.picking_type_id.warehouse_id)
        with self.assertRaisesRegex(UserError, 'recipe version'):
            order.write({'fp_recipe_version_id': False})

    def test_order_without_stages_is_standard(self):
        plain = self.env['product.product'].create({'name': 'Gift Box', 'is_storable': True})
        bom = self.env['mrp.bom'].create({
            'product_tmpl_id': plain.product_tmpl_id.id, 'product_qty': 1.0,
            'bom_line_ids': [(0, 0, {'product_id': self.box.id, 'product_qty': 1.0})]})
        order = self.env['mrp.production'].create({'product_id': plain.id, 'product_qty': 5.0, 'bom_id': bom.id})
        order.action_confirm()
        self.assertFalse(order.fp_stage_ids)
        self.assertFalse(order.fp_has_stages)

    def test_confirm_needs_lot_tracking(self):
        self.finished_product.tracking = 'none'
        order = self._order()
        with self.assertRaisesRegex(UserError, 'tracked by lots'):
            order.action_confirm()
        self.assertEqual(order.state, 'draft')

    def test_trial_orders_run_without_stages(self):
        _recipe, version = self._active_version()
        order = self._order(version=version, fp_is_trial=True)
        order.action_confirm()
        self.assertFalse(order.fp_stage_ids)

    def test_finished_check_needs_qc_tests(self):
        self.finished_template.unlink()
        order = self._order()
        order.action_confirm()
        self.assertIn('no finished-goods QC tests', order.message_ids[:1].body, "the order warns at confirmation")
        self._run_all_stages(order)
        with self.assertRaisesRegex(UserError, 'Produce'):
            order.action_fp_create_finished_check()
        order.button_mark_done()
        self.assertFalse(order.fp_qc_check_ids, "no tests: no finished check yet")
        self.assertEqual(order.fp_state, 'qc', "the batch waits in quarantine")
        with self.assertRaisesRegex(UserError, 'no finished-goods QC tests'):
            order.action_fp_create_finished_check()
        self.env['fp.quality.test.template'].create({
            'name': 'Biscuit finished', 'check_type': 'finished', 'product_id': self.finished_product.id,
            'line_ids': [(0, 0, {'name': 'Moisture', 'test_type': 'numeric', 'has_min': True, 'min_value': 2.0,
                                 'has_max': True, 'max_value': 4.0})]})
        order.action_fp_create_finished_check()
        self._record_qc(order.fp_qc_check_ids, 3.0)
        self.assertEqual(order.fp_state, 'done')

    def test_stages_run_in_sequence_then_the_order_is_produced(self):
        order = self._order(fp_batch_number='BATCH-0001')
        self.assertEqual(order.fp_state, 'draft')
        order.action_confirm()
        self.assertEqual(order.fp_state, 'confirmed')
        self.assertEqual(order.fp_lot_id.name, 'BATCH-0001', "the batch number names the lot")
        mixing, cooking = order.fp_stage_ids.sorted('sequence')
        self.assertEqual(order.fp_current_stage_id, mixing)
        self.assertEqual(order.fp_stage_progress, '0 / 2')
        self.assertTrue(mixing.can_start)
        self.assertFalse(cooking.can_start)
        with self.assertRaisesRegex(UserError, 'Stages run in sequence'):
            cooking.with_user(self.operator).action_start()
        with self.assertRaisesRegex(UserError, 'Complete the process stages: Mixing, Cooking'):
            order.button_mark_done()
        mixing.with_user(self.operator).action_start()
        self.assertEqual((order.state, order.fp_state), ('progress', 'in_progress'))
        self.assertEqual(order.qty_producing, 250.0)
        with self.assertRaisesRegex(UserError, 'Record a reading of Temperature'):
            self._complete(mixing)
        self._read(mixing, 65.0)
        self._complete(mixing)
        self.assertEqual(order.fp_current_stage_id, cooking)
        self.assertEqual(order.fp_stage_progress, '1 / 2')
        cooking.with_user(self.operator).action_start()
        self._read_all(cooking, 5.0)
        self._complete(cooking)
        self.assertFalse(order.fp_current_stage_id)
        self.assertFalse(order.fp_qc_check_ids, "the finished check follows the output")
        # output -> batch in quarantine -> finished-goods check
        order.button_mark_done()
        self.assertEqual((order.state, order.fp_state), ('done', 'qc'))
        lot = order.fp_lot_id
        self.assertEqual(lot.fp_qa_state, 'quarantine')
        self.assertEqual(order.move_finished_ids.filtered(lambda m: m.product_id == self.finished_product).lot_ids,
                         lot, "the batch lot is produced into stock")
        check = order.fp_qc_check_ids
        self.assertEqual((check.check_type, check.lot_id, check.origin), ('finished', lot, order.name))
        self.assertEqual(order.fp_qc_state, 'waiting')
        self._record_qc(check, 3.0)
        self.assertEqual(order.fp_qc_state, 'pass')
        self.assertEqual(lot.fp_qa_state, 'released', "pass releases the batch")
        self.assertEqual(order.fp_state, 'done')

    def test_batch_number_must_be_unique(self):
        self.env['stock.lot'].create({'name': 'USED-1', 'product_id': self.finished_product.id})
        with self.assertRaisesRegex(UserError, 'Batch number USED-1 is already used'):
            self._order(fp_batch_number='USED-1').action_confirm()

    def test_failed_finished_check_holds_the_batch(self):
        order = self._order()
        order.action_confirm()
        self._run_all_stages(order)
        order.button_mark_done()
        self._record_qc(order.fp_qc_check_ids, 9.0)
        self.assertEqual(order.fp_qc_check_ids.state, 'fail')
        self.assertEqual(order.fp_qc_state, 'fail')
        self.assertTrue(order.fp_on_hold, "fail holds the batch")
        self.assertEqual(order.fp_state, 'qc')
        # QA releases the hold; a retest that passes releases the batch
        order.fp_lot_id.fp_hold_ids.with_user(self.fp_manager).action_close('release', 'Sample error')
        retest = self.env['fp.quality.check'].create({
            'check_type': 'finished', 'product_id': self.finished_product.id, 'lot_id': order.fp_lot_id.id,
            'retest_of_id': order.fp_qc_check_ids.id})
        self.assertEqual(retest.fp_production_id, order, "a retest stays on the order")
        self._record_qc(retest, 3.0)
        self.assertEqual(order.fp_state, 'done')

    def _in_process_template(self, trigger):
        template = self.env['fp.quality.test.template'].create({
            'name': 'Dough check', 'check_type': 'in_process', 'product_id': self.finished_product.id,
            'line_ids': [(0, 0, {'name': 'Dough moisture', 'test_type': 'numeric', 'unit': '%',
                                 'has_min': True, 'min_value': 20.0, 'has_max': True, 'max_value': 30.0})]})
        return template

    def _order_with_check(self, trigger):
        _recipe, version = self._active_version()
        template = self._in_process_template(trigger)
        mixing = version.stage_ids.sorted('sequence')[0]
        mixing.with_context(fp_version_system_update=True).write(
            {'fp_qc_template_id': template.id, 'fp_qc_trigger': trigger})
        order = self._order(version=version)
        order.action_confirm()
        return order, order.fp_stage_ids.sorted('sequence')[0]

    def test_in_process_check_at_stage_end(self):
        order, mixing = self._order_with_check('end')
        self.assertEqual((mixing.qc_template_id.name, mixing.qc_state), ('Dough check', 'to_create'))
        mixing.with_user(self.operator).action_start()
        self.assertFalse(mixing.qc_check_ids, "an end check is not created at start")
        self._read(mixing, 65.0, confirm=False)
        self.assertFalse(mixing.qc_check_ids, "a draft reading does not create the check")
        mixing.with_user(self.operator).action_confirm_readings()
        check = mixing.qc_check_ids
        self.assertEqual((len(check), mixing.qc_check_count), (1, 1), "confirming the readings creates the check")
        self.assertEqual(mixing.state, 'in_progress')
        self.assertEqual((check.check_type, check.lot_id, check.fp_production_id),
                         ('in_process', order.fp_lot_id, order))
        self.assertEqual(mixing.qc_state, 'pending')
        with self.assertRaisesRegex(UserError, 'Validate the in-process check'):
            self._complete(mixing)
        self._record_qc(check, 25.0)
        self.assertEqual(mixing.qc_state, 'pass')
        self._complete(mixing)
        self.assertEqual(mixing.state, 'done')

    def test_in_process_check_at_stage_start_and_failure_holds(self):
        order, mixing = self._order_with_check('start')
        mixing.with_user(self.operator).action_start()
        check = mixing.qc_check_ids
        self.assertEqual(len(check), 1, "a start check is created when the stage starts")
        self._read(mixing, 65.0)
        with self.assertRaisesRegex(UserError, 'Validate the in-process check'):
            self._complete(mixing)
        with self.assertRaisesRegex(UserError, 'in-process check'):
            order.button_mark_done()
        self._record_qc(check, 50.0)
        self.assertEqual(mixing.qc_state, 'fail')
        self.assertTrue(order.fp_on_hold, "a failed in-process check holds the batch")
        with self.assertRaisesRegex(UserError, 'is on hold'):
            self._complete(mixing)
        order.fp_lot_id.fp_hold_ids.with_user(self.fp_manager).action_close('release', 'Re-mixed')
        self._complete(mixing)
        self.assertEqual(mixing.state, 'done')

    def _qc_reason(self, ncr, capa):
        reason = self.env['fp.hold.reason'].search([('code', '=', 'qc_failed')])
        reason.write({'creates_ncr': ncr, 'creates_capa': capa})
        return reason

    def test_failed_checks_follow_the_qc_failed_hold_reason(self):
        # in-process check, reason without NCR: the batch is held, nothing else
        self._qc_reason(False, False)
        order, mixing = self._order_with_check('start')
        mixing.with_user(self.operator).action_start()
        self._record_qc(mixing.qc_check_ids, 50.0)
        hold = order.fp_lot_id.fp_hold_ids
        self.assertEqual(hold.reason_id.code, 'qc_failed')
        self.assertFalse(hold.ncr_id)
        self.assertFalse(mixing.qc_check_ids.ncr_id)
        # finished check, reason with NCR and CAPA
        self._qc_reason(True, True)
        order2 = self._order()
        order2.action_confirm()
        self._run_all_stages(order2)
        order2.button_mark_done()
        check = order2.fp_qc_check_ids
        self._record_qc(check, 9.0)
        self.assertTrue(check.ncr_id)
        self.assertEqual(len(check.ncr_id.capa_ids), 1, "the reason asks for a CAPA")
        self.assertEqual(check.ncr_id.capa_ids.lot_id, order2.fp_lot_id)
        # NCR only
        self._qc_reason(True, False)
        _order3, stage = self._order_with_check('start')
        stage.with_user(self.operator).action_start()
        self._record_qc(stage.qc_check_ids, 50.0)
        self.assertTrue(stage.qc_check_ids.ncr_id)
        self.assertFalse(stage.qc_check_ids.ncr_id.capa_ids)

    def test_deviation_capa_follows_its_hold_reason(self):
        self.env['fp.hold.reason'].search([('code', '=', 'process_deviation')]).creates_capa = True
        order = self._order()
        order.action_confirm()
        mixing = order.fp_stage_ids.sorted('sequence')[0]
        mixing.with_user(self.operator).action_start()
        self._read(mixing, 90.0)
        ncr = order.fp_lot_id.fp_hold_ids.ncr_id
        self.assertTrue(ncr)
        self.assertEqual(len(ncr.capa_ids), 1)

    def test_cancel_cancels_the_open_check(self):
        order, mixing = self._order_with_check('start')
        mixing.with_user(self.operator).action_start()
        order.action_cancel()
        self.assertEqual((order.state, order.fp_state), ('cancel', 'cancel'))
        self.assertEqual(mixing.qc_check_ids.state, 'cancel')

    def test_line_change_moves_pending_stages(self):
        order = self._order(fp_workcenter_id=self.line1.id)
        order.action_confirm()
        order.write({'fp_workcenter_id': self.line2.id})
        self.assertEqual(order.fp_stage_ids.workcenter_id, self.line2, "pending stages follow the order's line")
        order.fp_stage_ids.sorted('sequence')[:1].with_user(self.operator).action_start()
        order.write({'fp_workcenter_id': self.line3.id})
        self.assertEqual(order.fp_stage_ids.sorted('sequence').workcenter_id.ids, [self.line2.id, self.line3.id],
                         "a started stage keeps its line")

    def test_allergen_changeover_needs_a_verified_cleaning(self):
        other, other_version = self._other_product_version()
        self.env['fp.allergen.changeover'].create({
            'from_product_id': self.finished_product.product_tmpl_id.id, 'to_product_id': other.product_tmpl_id.id,
            'changeover_type': 'custom', 'cleaning_level': 'swab_verify', 'cleaning_verification_required': True,
        })
        first = self._order(fp_workcenter_id=self.line1.id)
        first.action_confirm()
        first.fp_stage_ids.sorted('sequence')[:1].with_user(self.operator).action_start()
        # the next order on the same line makes another product
        second = self._order(product=other, version=other_version, product_qty=10.0, fp_workcenter_id=self.line1.id)
        second.action_confirm()
        stage = second.fp_stage_ids.sorted('sequence')[:1]
        with self.assertRaisesRegex(UserError, 'Allergen changeover on line'):
            stage.with_user(self.operator).action_start()
        # another line has no changeover
        third = self._order(product=other, version=other_version, product_qty=10.0, fp_workcenter_id=self.line2.id)
        third.action_confirm()
        third.fp_stage_ids.sorted('sequence')[:1].with_user(self.operator).action_start()
        # a Food Processing Manager starts it anyway with a reason; the override is logged
        wizard = self.env['fp.process.stage.override'].with_user(self.fp_manager).create(
            {'stage_id': stage.id, 'reason': 'Dedicated cleaning done, record follows'})
        self.assertIn('Allergen changeover', wizard.blocking)
        with self.assertRaises(AccessError):
            self.env['fp.process.stage.override'].with_user(self.operator).create({'stage_id': stage.id, 'reason': 'x'})
        wizard.action_confirm()
        self.assertEqual(stage.state, 'in_progress')
        self.assertTrue(self.env['fp.override'].search([('reason', '=', 'Dedicated cleaning done, record follows')]))

    def test_same_product_on_the_line_needs_no_changeover(self):
        first = self._order(fp_workcenter_id=self.line1.id)
        first.action_confirm()
        first.fp_stage_ids.sorted('sequence')[:1].with_user(self.operator).action_start()
        second = self._order(version=first.fp_recipe_version_id, fp_workcenter_id=self.line1.id)
        second.action_confirm()
        second.fp_stage_ids.sorted('sequence')[:1].with_user(self.operator).action_start()
        self.assertEqual(second.state, 'progress')

    def test_stage_gate_rules_apply(self):
        order = self._order()
        order.action_confirm()
        mixing = order.fp_stage_ids.sorted('sequence')[:1]
        gate_check = self.env.registry['fp.gate.check']
        original = gate_check._fp_gate_rules

        def blocking_rule(model, event, record):
            failures = original(model, event, record)
            if event == 'stage_start' and record._name == 'fp.process.stage':
                failures.append(('test_rule', 'Line not ready'))
            return failures

        gate_check._fp_gate_rules = blocking_rule
        try:
            with self.assertRaisesRegex(UserError, 'Line not ready'):
                mixing.with_user(self.operator).action_start()
        finally:
            gate_check._fp_gate_rules = original
        mixing.with_user(self.operator).action_start()
        self.assertEqual(mixing.state, 'in_progress')

    # ------------------------------------------------------------------
    # Process parameter capture
    # ------------------------------------------------------------------
    def test_readings_are_judged_and_cannot_be_changed(self):
        order = self._order()
        order.action_confirm()
        mixing = order.fp_stage_ids.sorted('sequence')[:1]
        param = mixing.parameter_ids
        self.assertEqual(param.limits_display, '60 .. 70 °C')
        with self.assertRaisesRegex(UserError, 'while the stage is in progress'):
            self._read(mixing, 65.0)
        mixing.with_user(self.operator).action_start()
        # a draft reading can be corrected or deleted, and does not hold the batch yet
        draft = self._read(mixing, 90.0, confirm=False)
        self.assertEqual((draft.state, draft.result), ('draft', 'deviation'))
        self.assertFalse(order.fp_on_hold, "a draft deviation does not hold the batch")
        self.assertEqual(order.fp_deviation_count, 0)
        draft.with_user(self.operator).write({'value': 64.0, 'note': 'Probe re-dipped'})
        self.assertEqual(draft.result, 'ok', "correcting the value judges it again")
        with self.assertRaisesRegex(UserError, 'Confirm the readings of Temperature'):
            self._complete(mixing)
        draft.with_user(self.operator).unlink()
        reading = self._read(mixing, 65.0)
        self.assertEqual((reading.state, reading.confirmed_by), ('confirmed', self.operator))
        self.assertEqual((reading.result, reading.order_id, reading.lot_id), ('ok', order, order.fp_lot_id))
        self.assertEqual(param.last_value, 65.0)
        with self.assertRaisesRegex(UserError, 'confirmed reading cannot be changed'):
            reading.with_user(self.operator).write({'value': 50.0})
        with self.assertRaisesRegex(UserError, 'confirmed reading cannot be changed'):
            reading.with_user(self.operator).write({'note': 'Probe 2'})
        with self.assertRaisesRegex(UserError, 'confirmed reading cannot be deleted'):
            reading.with_user(self.operator).unlink()
        # the stage form saves new readings through the stage
        mixing.with_user(self.operator).write({'reading_ids': [(0, 0, {
            'stage_parameter_id': param.id, 'value': 30.0})]})
        self.assertEqual(len(mixing.reading_ids), 2)
        self.assertEqual(mixing.draft_reading_count, 1)
        mixing.with_user(self.operator).action_confirm_readings()
        self.assertTrue(order.fp_on_hold, "confirming the out-of-limit reading holds the batch")
        self.assertEqual(param.display_name, 'Temperature')
        with self.assertRaisesRegex(UserError, 'has not started'):
            mixing.with_user(self.operator).write({'workcenter_id': self.line2.id})
        cooking = order.fp_stage_ids.sorted('sequence')[1]
        with self.assertRaisesRegex(UserError, 'does not belong to this stage'):
            self.env['fp.process.reading'].create({'stage_id': mixing.id,
                                                   'stage_parameter_id': cooking.parameter_ids[:1].id, 'value': 1.0})

    def test_readings_in_fahrenheit_are_stored_in_celsius(self):
        self.env.company.fp_temperature_unit = 'f'
        order = self._order()
        order.action_confirm()
        mixing = order.fp_stage_ids.sorted('sequence')[:1]
        self.assertEqual(mixing.parameter_ids.limits_display, '140 .. 158 °F')
        mixing.with_user(self.operator).action_start()
        reading = self._read(mixing, 149.0)
        self.assertAlmostEqual(reading.value_base, 65.0)
        self.assertEqual(reading.result, 'ok')

    def test_deviation_holds_the_batch(self):
        order = self._order()
        order.action_confirm()
        mixing, cooking = order.fp_stage_ids.sorted('sequence')
        mixing.with_user(self.operator).action_start()
        reading = self._read(mixing, 82.0)
        self.assertEqual(reading.result, 'deviation')
        self.assertTrue(reading.hold_id, "the shared fp_base hold is raised")
        self.assertEqual(reading.hold_id.lot_id, order.fp_lot_id)
        self.assertEqual(reading.hold_id.reason_id.code, 'process_deviation')
        self.assertTrue(reading.hold_id.ncr_id, "and an NCR is opened")
        self.assertEqual(order.fp_lot_id.fp_status, 'on_hold')
        self.assertTrue(order.fp_on_hold)
        self.assertEqual(order.fp_open_hold_count, 1)
        self.assertIn(order, self.env['mrp.production'].search([('fp_on_hold', '=', True)]))
        self.assertEqual(order.fp_deviation_count, 1)
        # a corrected reading is a new reading; the stage still waits for QA
        self._read(mixing, 66.0)
        with self.assertRaisesRegex(UserError, 'is on hold'):
            self._complete(mixing)
        reading.hold_id.with_user(self.fp_manager).action_close('release', 'Probe out of calibration, product fine')
        self.assertFalse(order.fp_on_hold)
        self._complete(mixing)
        cooking.with_user(self.operator).action_start()
        self.assertEqual(cooking.state, 'in_progress')

    # ------------------------------------------------------------------
    # Access and menus
    # ------------------------------------------------------------------
    def test_access_and_menus(self):
        order = self._order()
        order.action_confirm()
        employee = self.env['res.users'].create({
            'name': 'Office', 'login': 'fp_prod_office', 'group_ids': [(6, 0, [self.env.ref('base.group_user').id])]})
        with self.assertRaises(AccessError):
            order.fp_stage_ids.with_user(employee).read(['name'])
        self.assertEqual([s.order_id.name for s in order.fp_stage_ids.with_user(self.operator)], [order.name] * 2,
                         "operators read the order of their stages")
        menus = self.env['ir.ui.menu'].with_user(self.operator)._visible_menu_ids()
        for xmlid in ('menu_fp_production_root', 'menu_fp_process_stages', 'menu_fp_process_readings'):
            self.assertIn(self.env.ref(f'fp_production.{xmlid}').id, menus)
        self.assertNotIn(self.env.ref('fp_production.menu_fp_manufacturing_orders').id, menus,
                         "manufacturing orders need the Manufacturing user role")
        self.operator.group_ids = [(4, self.env.ref('mrp.group_mrp_user').id)]
        self.env.invalidate_all()
        self.assertIn(self.env.ref('fp_production.menu_fp_manufacturing_orders').id,
                      self.env['ir.ui.menu'].with_user(self.operator)._visible_menu_ids())
        self.assertNotIn(self.env.ref('fp_production.menu_fp_production_root').id,
                         self.env['ir.ui.menu'].with_user(employee)._visible_menu_ids())

    def test_forms_open(self):
        order = self._order()
        order.action_confirm()
        Form(order)
        Form(order.fp_stage_ids[:1].with_user(self.operator))

    def test_line_without_sanitation_plan_must_be_cleaned_first(self):
        if 'fp.sanitation.plan' not in self.env:
            self.skipTest("fp_safety is not installed")
        self.env.ref('base.group_user').sudo().implied_ids |= self.sanitation_group
        order = self._order(fp_workcenter_id=self.line2.id)
        order.action_confirm()
        stage = order.fp_stage_ids.sorted('sequence')[:1]
        with self.assertRaisesRegex(UserError, 'Clean line .* first. It has no sanitation plan'):
            stage.with_user(self.operator).action_start()
        # with the feature switched off nothing is checked
        self.env.ref('base.group_user').sudo().implied_ids -= self.sanitation_group
        stage.with_user(self.operator).action_start()
        self.assertEqual(stage.state, 'in_progress')

    def test_line_cleaning_from_fp_safety(self):
        """With fp_safety installed: a stage starts only on a line with a valid verified cleaning, and a verified
        cleaning after the previous product lifts the allergen changeover block."""
        if 'fp.sanitation.plan' not in self.env:
            self.skipTest("fp_safety is not installed")
        self.env.ref('base.group_user').sudo().implied_ids |= self.sanitation_group
        plant = self.plant
        plan = self.env['fp.sanitation.plan'].create({
            'name': 'Line 1 cleaning', 'plant_id': plant.id, 'line_id': self.line1.id, 'gate_stage_start': True,
            'validity_hours': 24})
        other = self.env['product.product'].create({
            'name': 'Plain Cracker', 'is_storable': True, 'tracking': 'lot', 'uom_id': self.kg_uom.id,
            'fp_is_food': True})
        self.env['fp.quality.test.template'].create({
            'name': 'Cracker finished', 'check_type': 'finished', 'product_id': other.id,
            'line_ids': [(0, 0, {'name': 'Moisture', 'test_type': 'numeric', 'has_min': True, 'min_value': 1.0,
                                 'has_max': True, 'max_value': 5.0})]})
        self.env['fp.allergen.changeover'].create({
            'from_product_id': self.finished_product.product_tmpl_id.id, 'to_product_id': other.product_tmpl_id.id,
            'changeover_type': 'custom', 'cleaning_level': 'swab_verify', 'cleaning_verification_required': True})

        def clean():
            log = self.env['fp.sanitation.log'].create({'plan_id': plan.id})
            log.action_done()
            log.action_verify()

        first = self._order(fp_workcenter_id=self.line1.id)
        first.action_confirm()
        stage = first.fp_stage_ids.sorted('sequence')[:1]
        with freeze_time('2026-12-18 07:00:00'):
            with self.assertRaisesRegex(UserError, 'Clean line .* first.*no verified cleaning yet'):
                stage.with_user(self.operator).action_start()
            clean()
        with freeze_time('2026-12-18 08:00:00'):
            stage.with_user(self.operator).action_start()

        _recipe, version = self._create_basic_recipe_version(product=other)
        version.with_user(self.rnd_user).action_move_to_trial()
        version.with_user(self.qa_user).action_approve('Trial passed')
        version.with_user(self.qa_user).action_activate('Release')
        second = self._order(product=other, version=version, product_qty=10.0, fp_workcenter_id=self.line1.id)
        second.action_confirm()
        next_stage = second.fp_stage_ids.sorted('sequence')[:1]
        with freeze_time('2026-12-18 09:00:00'):
            # the line is still within its 24 h cleaning, but the product changed: changeover cleaning needed
            with self.assertRaisesRegex(UserError, 'Allergen changeover'):
                next_stage.with_user(self.operator).action_start()
            clean()
        with freeze_time('2026-12-18 09:30:00'):
            next_stage.with_user(self.operator).action_start()
        self.assertEqual(next_stage.state, 'in_progress')

    # ------------------------------------------------------------------
    # Yield and loss, waste, downtime and OEE
    # ------------------------------------------------------------------
    def test_yield_needs_output_and_a_loss_reason_above_tolerance(self):
        self.env.company.fp_yield_tolerance_pct = 2.0
        order = self._order()
        order.action_confirm()
        mixing, cooking = order.fp_stage_ids.sorted('sequence')
        mixing.with_user(self.operator).action_start()
        self.assertEqual(mixing.input_qty, 250.0, "the first stage takes the ingredients of the order")
        self.assertEqual(mixing.expected_qty, 250.0)
        self._read(mixing, 65.0)
        with self.assertRaisesRegex(UserError, 'actual output'):
            mixing.with_user(self.operator).action_complete()
        mixing.with_user(self.operator).write({'output_qty': 240.0})
        self.assertAlmostEqual(mixing.yield_pct, 96.0)
        self.assertAlmostEqual(mixing.loss_qty, 10.0)
        self.assertAlmostEqual(mixing.yield_variance_pct, 4.0)
        self.assertTrue(mixing.loss_reason_required)
        with self.assertRaisesRegex(UserError, 'loss reason'):
            mixing.with_user(self.operator).action_complete()
        mixing.with_user(self.operator).write({'loss_reason_id': self.env.ref('fp_base.loss_spillage').id,
                                               'loss_note': 'Bowl overfilled'})
        mixing.with_user(self.operator).action_complete()
        self.assertEqual(mixing.state, 'done')
        with self.assertRaisesRegex(UserError, 'in progress'):
            mixing.with_user(self.operator).write({'output_qty': 250.0})
        # the next stage starts from the output of the previous one; 1.5% short is within the tolerance
        cooking.with_user(self.operator).action_start()
        self.assertEqual(cooking.input_qty, 240.0)
        self._read_all(cooking, 5.0)
        cooking.with_user(self.operator).write({'output_qty': 236.4})
        self.assertFalse(cooking.loss_reason_required)
        cooking.with_user(self.operator).action_complete()
        self.assertEqual(order.fp_input_qty, 250.0)
        self.assertAlmostEqual(order.fp_output_qty, 236.4)
        self.assertAlmostEqual(order.fp_yield_pct, 94.56)
        self.assertAlmostEqual(order.fp_loss_qty, 13.6)

    def test_waste_cost_and_quality(self):
        self.flour.standard_price = 2.0   # 150 kg
        self.sugar.standard_price = 4.0   # 75 kg
        self.almond.standard_price = 20.0  # 25 kg -> 1100 for 250 kg of input: 4.40 per kg
        disposal = self.env.ref('fp_production.waste_disposal_landfill')
        disposal.cost_per_unit = 0.5
        order = self._order()
        order.action_confirm()
        mixing = order.fp_stage_ids.sorted('sequence')[0]
        with self.assertRaisesRegex(UserError, 'in progress'):
            mixing.with_user(self.operator).write({'waste_ids': [(0, 0, {
                'category_id': self.env.ref('fp_production.waste_cat_spillage').id, 'qty': 1.0})]})
        mixing.with_user(self.operator).action_start()
        mixing.with_user(self.operator).write({'waste_ids': [(0, 0, {
            'category_id': self.env.ref('fp_production.waste_cat_rejects').id, 'qty': 10.0,
            'disposal_id': disposal.id, 'note': 'Burnt batch end'})]})
        waste = mixing.waste_ids
        self.assertEqual(waste.order_id, order)
        self.assertTrue(waste.name.startswith('WST/'))
        self.assertTrue(waste.quality_loss)
        self.assertAlmostEqual(waste.material_unit_cost, 4.4)
        self.assertAlmostEqual(waste.material_cost, 44.0)
        self.assertAlmostEqual(waste.disposal_cost, 5.0)
        self.assertAlmostEqual(waste.total_cost, 49.0)
        self.assertEqual(mixing.reject_qty, 10.0)
        with self.assertRaises(UserError):
            self.env['fp.production.waste'].with_user(self.operator).create({
                'stage_id': mixing.id, 'category_id': self.env.ref('fp_production.waste_cat_trimmings').id,
                'qty': -1.0})
        self._read(mixing, 65.0)
        self.assertEqual(mixing.output_qty, 240.0, "output = input - waste while it is not typed")
        mixing.with_user(self.operator).output_qty = 250.0  # weighed: the rejects were extra product
        self._complete(mixing)
        self.assertEqual(mixing.output_qty, 250.0)
        self.assertAlmostEqual(mixing.good_qty, 240.0)
        self.assertAlmostEqual(mixing.quality_pct, 96.0)
        self.assertEqual(order.fp_waste_count, 1)
        self.assertAlmostEqual(order.fp_waste_cost, 49.0)
        order.action_cancel()
        with self.assertRaisesRegex(UserError, 'closed'):
            waste.with_user(self.operator).qty = 5.0

    def test_stop_restart_and_oee(self):
        workcenter = self.env['mrp.workcenter'].create({'name': 'Mixer 1'})
        order = self._order()
        order.action_confirm()
        mixing = order.fp_stage_ids.sorted('sequence')[0]  # expected duration 20 min
        mixing.workcenter_id = False  # the line is chosen when the stage stops
        equipment_failure = self.env.ref('mrp.block_reason1')
        with freeze_time('2026-12-23 10:00:00'):
            mixing.with_user(self.operator).action_start()
        self.assertFalse(mixing.downtime_ids, "no work center: no Odoo time log")
        with freeze_time('2026-12-23 10:05:00'):
            wizard = self.env['fp.stage.stop'].with_user(self.operator).create({
                'stage_id': mixing.id, 'loss_id': equipment_failure.id, 'workcenter_id': workcenter.id,
                'description': 'Paddle jammed'})
            wizard.action_confirm()
        self.assertEqual(mixing.workcenter_id, workcenter)
        self.assertTrue(mixing.is_stopped)
        self.assertEqual(workcenter.working_state, 'blocked')
        with freeze_time('2026-12-23 10:06:00'):
            with self.assertRaisesRegex(UserError, 'already stopped'):
                mixing.with_user(self.operator)._fp_stop(equipment_failure)
            self._read(mixing, 65.0)
            mixing.with_user(self.operator).output_qty = 250.0
            with self.assertRaisesRegex(UserError, 'restart'):
                mixing.with_user(self.operator).action_complete()
        with freeze_time('2026-12-23 10:20:00'):
            mixing.with_user(self.operator).action_restart()
        self.assertFalse(mixing.is_stopped)
        with freeze_time('2026-12-23 10:45:00'):
            mixing.with_user(self.operator).action_complete()
        # 45 min elapsed, 15 min stopped, 30 min run for 20 min expected
        self.assertAlmostEqual(mixing.elapsed_minutes, 45.0)
        self.assertAlmostEqual(mixing.downtime_minutes, 15.0)
        self.assertAlmostEqual(mixing.run_minutes, 30.0)
        self.assertEqual(mixing.stop_count, 1)
        self.assertAlmostEqual(mixing.availability_pct, 66.67, places=2)
        self.assertAlmostEqual(mixing.performance_pct, 66.67, places=2)
        self.assertAlmostEqual(mixing.quality_pct, 100.0)
        self.assertAlmostEqual(mixing.oee_pct, 44.44, places=2)
        logs = mixing.sudo().downtime_ids
        self.assertFalse(logs.filtered(lambda log: not log.date_end), "every log is closed")
        self.assertEqual(logs.filtered(lambda log: log.loss_type == 'availability').loss_id, equipment_failure)
        performance = logs.filtered(lambda log: log.loss_type == 'performance')
        self.assertAlmostEqual(sum(performance.mapped('duration')), 10.0,
                               msg="the 10 min beyond the expected duration are a performance loss")
        # the first 5 min ran before the work center was chosen: Odoo logs 25 min of running, 10 of them slow
        self.assertAlmostEqual(sum(logs.filtered(lambda log: log.loss_type == 'productive').mapped('duration')), 15.0)
        self.assertEqual(order.fp_stop_count, 1)
        self.assertAlmostEqual(order.fp_oee_pct, 44.44, places=2)
        with self.assertRaisesRegex(UserError, 'not stopped'):
            mixing.with_user(self.operator).action_restart()

    def test_waste_fills_the_output_until_it_is_typed(self):
        order = self._order()
        order.action_confirm()
        mixing = order.fp_stage_ids.sorted('sequence')[0]
        mixing.with_user(self.operator).action_start()
        self.assertFalse(mixing.output_qty, "no waste yet: the operator enters the output")
        spill = self.env.ref('fp_production.waste_cat_spillage')
        mixing.with_user(self.operator).write({'waste_ids': [(0, 0, {'category_id': spill.id, 'qty': 2.0})]})
        self.assertEqual(mixing.output_qty, 248.0)
        self.assertFalse(mixing.output_manual)
        waste = self.env['fp.production.waste'].with_user(self.operator).create(
            {'stage_id': mixing.id, 'category_id': spill.id, 'qty': 3.0})
        self.assertTrue(waste.material_unit_cost >= 0.0)
        self.assertEqual(mixing.output_qty, 245.0, "waste recorded from the Waste menu counts too")
        mixing.with_user(self.operator).output_qty = 243.5  # weighed
        self.assertTrue(mixing.output_manual)
        waste.with_user(self.operator).qty = 1.0
        self.assertEqual(mixing.output_qty, 243.5, "a typed output is kept")
        # typing input - waste again lets the waste drive the output once more
        mixing.with_user(self.operator).output_qty = 247.0
        self.assertFalse(mixing.output_manual)
        waste.with_user(self.operator).unlink()
        self.assertEqual(mixing.output_qty, 248.0)

    def test_no_changeover_check_without_allergen_roll_up(self):
        """With Allergen roll-up off, products follow each other on a line without a changeover cleaning."""
        other, other_version = self._other_product_version()
        self.env['fp.allergen.changeover'].create({
            'from_product_id': self.finished_product.product_tmpl_id.id, 'to_product_id': other.product_tmpl_id.id,
            'changeover_type': 'custom', 'cleaning_level': 'swab_verify', 'cleaning_verification_required': True,
        })
        self.assertTrue(self.env['fp.gate.check']._fp_allergen_changeover_enabled())
        self.env.ref('base.group_user').sudo().implied_ids -= self.allergen_group
        self.assertFalse(self.env['fp.gate.check']._fp_allergen_changeover_enabled())
        first = self._order(fp_workcenter_id=self.line1.id)
        first.action_confirm()
        first.fp_stage_ids.sorted('sequence')[:1].with_user(self.operator).action_start()
        second = self._order(product=other, version=other_version, product_qty=10.0, fp_workcenter_id=self.line1.id)
        second.action_confirm()
        stage = second.fp_stage_ids.sorted('sequence')[:1]
        stage.with_user(self.operator).action_start()
        self.assertEqual(stage.state, 'in_progress')
