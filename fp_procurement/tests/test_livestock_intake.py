from lxml import etree

from odoo import Command
from odoo.exceptions import AccessError, RedirectWarning, UserError, ValidationError
from odoo.tests import Form
from odoo.tests.common import TransactionCase


class TestLivestockIntake(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.company.write({'fp_livestock_enabled': True})
        cls.vendor = cls.env['res.partner'].create({'name': 'Hill Farm', 'is_company': True})
        # nothing is delivered: the company configures its own templates
        cls.templates = {}
        for check_type, flag in (('livestock', 'is_livestock_check'), ('carcass', 'is_carcass_check')):
            cls.templates[check_type] = cls.env['fp.quality.test.template'].create({
                'name': check_type, 'check_type': check_type, 'blocking': False,
                'line_ids': [Command.create({'parameter_id': parameter.id, 'name': parameter.name, 'test_type': 'pass_fail'})
                             for parameter in cls.env['fp.qc.parameter'].search([(flag, '=', True)])]})
        cls.order = cls.env['purchase.order'].create({'partner_id': cls.vendor.id, 'order_line': [Command.create({
            'product_id': cls.env['product.product'].create({'name': 'Live Cow', 'fp_is_animal': True}).id,
            'product_qty': 1, 'price_unit': 1})]})
        cls.order.button_confirm()

    def _intake(self, results=('fit', 'fit')):
        lines = [
            Command.create({'tag_number': f'TAG{i}', 'live_weight': 400.0, 'health_check_result': r})
            for i, r in enumerate(results, 1)
        ]
        return self.env['livestock.intake'].create({
            'partner_id': self.vendor.id, 'purchase_id': self.order.id, 'declared_count': len(results) + 1,
            'holding_reference': 'FARM-9', 'line_ids': lines,
        })

    def _run_tests(self, check):
        """Enter the test results of a health check from the result chosen for the batch: fit passes every test,
        rejected fails every test, held and dead fail the first one. A pending batch is left untouched."""
        lines = check.line_ids
        result = check.health_result
        if result == 'pending':
            return
        lines.write({'result_select': 'pass'})
        if result == 'rejected':
            lines.write({'result_select': 'fail'})
        elif result != 'fit':
            lines[:1].write({'result_select': 'fail'})

    def _check_of(self, line):
        return self.env['fp.quality.check'].search([('livestock_line_id', '=', line.id), ('state', '!=', 'cancel')])

    def _give_reason(self, line, reason, outcome=False):
        """The reason of a rejected or held-back batch, and what happens to it, are entered on its health check."""
        self._check_of(line).write({
            'rejection_reason_id': self.env.ref('fp_procurement.' + reason).id, 'outcome': outcome})

    def _complete(self, intake, user=None):
        """The health check of every batch is done in its QC check, then the inspection is completed."""
        for check in intake.qc_check_ids.filtered(lambda c: c.state in ('draft', 'in_progress')):
            self._run_tests(check)
            (check.with_user(user) if user else check).action_validate()
        if intake.state != 'lairage':  # moved on automatically by the last check
            return True
        return (intake.with_user(user) if user else intake).action_complete_health_check()

    def _inspect(self, carcass):
        """The inspection check of the carcass is done (passing when the carcass is passed, else failing),
        then the inspection is completed."""
        check = carcass.sudo().qc_check_id
        if check and check.state in ('draft', 'in_progress') and carcass.inspection_result != 'pending':
            lines = check.line_ids
            lines.write({'result_select': 'pass'})
            if carcass.inspection_result != 'passed':
                lines[:1].write({'result_select': 'fail'})
            check.with_env(carcass.env).with_context(fp_carcass_decided=True).action_validate()
        if carcass.state not in ('draft', 'retained'):  # completed by the check
            return True
        return carcass.action_complete_inspection()

    def test_01_switch_off_blocks_new_intake(self):
        self.company.fp_livestock_enabled = False
        with self.assertRaises(UserError):
            self._intake()

    def test_02_cannot_switch_off_with_open_intake(self):
        self._intake()
        with self.assertRaises(UserError):
            self.company.fp_livestock_enabled = False

    def test_03_flow_creates_carcasses_and_ncr_for_unfit(self):
        intake = self._intake(('fit', 'fit', 'dead'))
        self.assertEqual((intake.received_count, intake.fit_count, intake.rejected_count), (3, 2, 1))
        self.assertEqual(intake.count_difference, -1)
        intake.action_start_lairage()
        self._complete(intake)
        self.assertEqual(intake.state, 'inspected')
        self.assertEqual(len(intake.qc_check_ids.ncr_id), 1)  # only the dead one failed
        self.assertEqual(intake.fp_ncr_id, intake.qc_check_ids.ncr_id)
        self.assertIn(intake.name, intake.fp_ncr_id.description)
        intake.action_create_carcasses()
        self.assertEqual(intake.state, 'inspected')  # the dead animal still has to be disposed of
        intake.action_confirm_disposals()
        self.assertEqual(intake.state, 'done')
        self.assertEqual(len(intake.carcass_ids), 2)
        self.assertEqual(intake.carcass_ids[0].holding_reference, 'FARM-9')
        intake.action_create_carcasses()  # a second call adds nothing
        self.assertEqual(len(intake.carcass_ids), 2)

    def test_04_pending_result_blocks_inspection(self):
        intake = self._intake(('fit', 'pending'))
        intake.action_start_lairage()
        with self.assertRaises(UserError):
            self._complete(intake)

    def test_05_switch_off_allowed_when_closed_and_history_kept(self):
        intake = self._intake(('fit',))
        intake.action_start_lairage()
        self._complete(intake)
        intake.action_create_carcasses()
        self.company.fp_livestock_enabled = False
        self.assertTrue(intake.exists())

    def test_06_carcass_without_live_intake_and_inspection(self):
        self.company.write({'fp_livestock_enabled': False, 'fp_carcass_enabled': True})
        carcass = self.env['carcass.intake'].create({
            'partner_id': self.vendor.id, 'carcass_number': 'C-100', 'hot_weight': 250.0,
        })
        with self.assertRaises(UserError):
            self._inspect(carcass)  # result still pending
        carcass.write({'inspection_result': 'partial', 'rejected_weight': 20.0})
        with self.assertRaises(UserError):
            self._inspect(carcass)  # reason missing
        carcass.write({'rejection_reason_id': self.env.ref('fp_procurement.reason_localized_lesion').id,
                       'rejection_reason': 'Liver lesion'})
        self._inspect(carcass)
        self.assertEqual(carcass.state, 'disposal')  # the trimmed part still has to be disposed of
        self.assertEqual(carcass.accepted_weight, 230.0)
        self.assertTrue(carcass.fp_ncr_id)

    def test_07_yield_and_weight_checks(self):
        intake = self._intake(('fit',))
        intake.action_start_lairage()
        self._complete(intake)
        intake.action_create_carcasses()
        carcass = intake.carcass_ids
        carcass.hot_weight = 240.0
        self.assertAlmostEqual(carcass.yield_percent, 60.0)
        with self.assertRaises(ValidationError):
            carcass.rejected_weight = 500.0

    def test_08_menu_is_hidden_while_switched_off(self):
        menu = self.env.ref('fp_procurement.menu_livestock_intake')
        parent = menu.parent_id
        Menu = self.env['ir.ui.menu']
        self.company.write({'fp_livestock_enabled': True})
        shown = Menu.load_web_menus(False)
        self.assertIn(menu.id, shown)
        self.assertIn(menu.id, shown[parent.id]['children'])
        self.company.fp_livestock_enabled = False
        hidden = Menu.load_web_menus(False)
        self.assertNotIn(menu.id, hidden)
        self.assertNotIn(menu.id, hidden[parent.id]['children'])
        # the carcass menu stays while carcass intake is on, and the cached data was not damaged
        carcass_menu = self.env.ref('fp_procurement.menu_carcass_intake')
        self.assertIn(carcass_menu.id, hidden)
        self.company.write({'fp_livestock_enabled': True})
        self.assertIn(menu.id, Menu.load_web_menus(False))
        # a company that does not handle meat sees neither menu
        self.company.write({'fp_livestock_enabled': False, 'fp_carcass_enabled': False})
        none = Menu.load_web_menus(False)
        self.assertNotIn(menu.id, none)
        self.assertNotIn(carcass_menu.id, none)

    def test_09_livestock_needs_carcass(self):
        self.company.write({'fp_livestock_enabled': False, 'fp_carcass_enabled': False})
        self.company.write({'fp_livestock_enabled': True})
        self.assertTrue(self.company.fp_carcass_enabled)  # switching livestock on switches carcass on
        with self.assertRaises(UserError):
            self.company.write({'fp_carcass_enabled': False})  # blocked while livestock is on
        self.company.write({'fp_livestock_enabled': False, 'fp_carcass_enabled': False})
        self.assertFalse(self.company.fp_carcass_enabled)
        with self.assertRaises(UserError):
            self.env['carcass.intake'].create({'partner_id': self.vendor.id, 'carcass_number': 'X-1'})

    def test_10_cannot_switch_carcass_off_with_open_carcass(self):
        self.company.write({'fp_livestock_enabled': False})
        carcass = self.env['carcass.intake'].create({'partner_id': self.vendor.id, 'carcass_number': 'X-2'})
        with self.assertRaises(UserError):
            self.company.write({'fp_carcass_enabled': False})
        carcass.action_cancel()
        self.company.write({'fp_carcass_enabled': False})

    def _carcass(self, number, **vals):
        return self.env['carcass.intake'].create(dict({
            'partner_id': self.vendor.id, 'carcass_number': number, 'hot_weight': 250.0,
        }, **vals))

    def _stock_qty(self, lot):
        return sum(self.env['stock.quant'].search([
            ('lot_id', '=', lot.id), ('location_id.usage', '=', 'internal')]).mapped('quantity'))

    def test_11_passed_carcass_becomes_a_quarantined_lot_in_stock(self):
        carcass = self._carcass('LOT-1', species='cattle', inspection_result='passed',
                                holding_reference='FARM-1')
        self.assertEqual(carcass.product_id, self.env.ref('fp_procurement.product_carcass_cattle'))
        self._inspect(carcass)
        lot = carcass.lot_id
        self.assertEqual(lot.name, 'LOT-1')
        self.assertEqual(lot.product_id, carcass.product_id)
        self.assertEqual(self._stock_qty(lot), 250.0)
        self.assertEqual(lot.fp_status, 'quarantine')
        self.assertEqual(lot.fp_carcass_id, carcass)
        self.assertEqual(lot.fp_holding_reference, 'FARM-1')
        self.assertFalse(carcass.hold_id)

    def _reason(self, xmlid='reason_localized_lesion'):
        return self.env.ref('fp_procurement.' + xmlid).id

    def test_12_trimmed_carcass_is_held_until_the_rejected_part_is_disposed_of(self):
        carcass = self._carcass('LOT-2', inspection_result='partial', rejected_weight=40.0,
                                rejection_reason_id=self._reason(), rejection_reason='Abscess in the hind quarter')
        self._inspect(carcass)
        self.assertEqual(carcass.state, 'disposal')
        self.assertEqual(self._stock_qty(carcass.lot_id), 210.0)  # only the accepted weight
        self.assertEqual(carcass.lot_id.fp_status, 'on_hold')
        self.assertTrue(carcass.hold_id)
        with self.assertRaises(UserError):
            carcass.action_confirm_disposal()  # nothing recorded yet
        self.env['carcass.disposal'].create({'carcass_id': carcass.id, 'weight': 30.0})
        with self.assertRaises(UserError):
            carcass.action_confirm_disposal()  # 30 kg disposed of, 40 kg rejected
        self.env['carcass.disposal'].create({'carcass_id': carcass.id, 'weight': 10.0, 'method': 'destruction'})
        self.assertEqual(carcass.disposed_weight, 40.0)
        carcass.action_confirm_disposal()
        self.assertEqual(carcass.state, 'inspected')
        self.assertEqual(carcass.hold_id.state, 'closed')  # the hold is released
        self.assertNotEqual(carcass.lot_id.fp_status, 'on_hold')

    def test_13_rejected_carcass_has_no_lot_and_the_whole_carcass_is_disposed_of(self):
        carcass = self._carcass('LOT-3', inspection_result='rejected',
                                rejection_reason_id=self._reason('reason_disease'), rejection_reason='Septicaemia')
        self._inspect(carcass)
        self.assertFalse(carcass.lot_id)
        self.assertEqual(carcass.accepted_weight, 0.0)
        self.assertEqual(carcass.rejected_weight, 250.0)  # the whole carcass
        self.assertEqual(carcass.state, 'disposal')
        self.env['carcass.disposal'].create({'carcass_id': carcass.id, 'weight': 250.0})
        carcass.action_confirm_disposal()
        self.assertEqual(carcass.state, 'inspected')

    def test_14_product_follows_species(self):
        carcass = self._carcass('LOT-4', species='goat')
        self.assertEqual(carcass.product_id, self.env.ref('fp_procurement.product_carcass_goat'))
        carcass.species = 'pig'
        self.assertEqual(carcass.product_id, self.env.ref('fp_procurement.product_carcass_pig'))

    def test_15_animal_intake_carcass_carries_origin_to_the_lot(self):
        intake = self._intake(('fit',))
        intake.action_start_lairage()
        self._complete(intake)
        intake.action_create_carcasses()
        carcass = intake.carcass_ids
        carcass.write({'hot_weight': 230.0, 'inspection_result': 'passed'})
        self._inspect(carcass)
        self.assertEqual(carcass.lot_id.fp_holding_reference, 'FARM-9')
        self.assertEqual(self._stock_qty(carcass.lot_id), 230.0)

    def test_16_poultry_batches_are_counted_together(self):
        intake = self.env['livestock.intake'].create({
            'partner_id': self.vendor.id, 'purchase_id': self.order.id, 'species': 'poultry', 'declared_count': 1000,
            'holding_reference': 'FARM-P',
            'line_ids': [
                Command.create({'tag_number': 'PB1', 'animal_count': 520, 'dead_count': 6,
                                'live_weight': 988.0, 'health_check_result': 'fit'}),
                Command.create({'tag_number': 'PB2', 'animal_count': 480, 'dead_count': 3,
                                'live_weight': 902.4, 'health_check_result': 'fit'}),
            ],
        })
        self.assertEqual(intake.received_count, 1000)
        self.assertEqual(intake.count_difference, 0)
        self.assertEqual(intake.dead_count, 9)
        self.assertEqual(intake.fit_count, 991)
        self.assertEqual(intake.rejected_count, 9)
        self.assertAlmostEqual(intake.average_live_weight, 1.8904, places=3)
        self.assertAlmostEqual(intake.line_ids[0].average_weight, 988.0 / 520, places=3)
        intake.action_start_lairage()
        self._complete(intake)
        intake.action_create_carcasses()
        self.assertEqual(sorted(intake.carcass_ids.mapped('piece_count')), [477, 514])
        batch = intake.carcass_ids.filtered(lambda c: c.piece_count == 514)
        batch.write({'hot_weight': 720.0, 'inspection_result': 'passed'})
        self.assertAlmostEqual(batch.average_carcass_weight, 720.0 / 514, places=3)
        self._inspect(batch)
        self.assertEqual(self._stock_qty(batch.lot_id), 720.0)

    def test_17_batch_count_checks(self):
        intake = self._intake(('fit',))
        line = intake.line_ids
        with self.assertRaises(ValidationError):
            line.dead_count = 2  # more dead than animals in a single-animal line
        with self.assertRaises(ValidationError):
            line.animal_count = 0
        line.write({'animal_count': 10, 'dead_count': 10})
        intake.action_start_lairage()
        self._complete(intake)
        intake.action_create_carcasses()
        self.assertFalse(intake.carcass_ids)  # nothing arrived alive, so no carcass record

    def _weighed_intake(self, net_weight, line_weights=(0.0, 0.0), counts=(300, 200)):
        self._truck = getattr(self, '_truck', 0) + 1
        entry = self.env['gate.entry'].create({
            'vehicle_number': 'MH01AA%04d' % self._truck, 'driver_name': 'Driver', 'partner_id': self.vendor.id,
            'purchase_id': self.order.id, 'inspection_skipped': True,  # these tests are about weights, not the vehicle inspection
        })
        self.env['weighbridge.ticket'].create({
            'gate_entry_id': entry.id, 'gross_weight': net_weight + 1500.0, 'tare_weight': 1500.0,
            'state': 'done', 'weight_source': 'manual',
        })
        return self.env['livestock.intake'].create({
            'partner_id': self.vendor.id, 'species': 'poultry', 'gate_entry_id': entry.id,
            'line_ids': [
                Command.create({'tag_number': f'WB{i}', 'animal_count': c, 'live_weight': w,
                                'health_check_result': 'fit'})
                for i, (c, w) in enumerate(zip(counts, line_weights), 1)
            ],
        })

    def test_18_weighbridge_weight_is_the_live_weight(self):
        intake = self._weighed_intake(1000.0, line_weights=(600.0, 410.0))
        self.assertEqual(intake.weighbridge_weight, 1000.0)
        self.assertEqual(intake.line_weight_total, 1010.0)
        self.assertEqual(intake.total_live_weight, 1000.0)
        self.assertAlmostEqual(intake.weight_difference_percent, 1.0)
        self.assertAlmostEqual(intake.average_live_weight, 2.0)  # 1000 kg over 500 birds

    def test_19_use_weighbridge_weight_shares_it_over_the_lines(self):
        empty = self._weighed_intake(1000.0)  # no line weights: shared by count
        empty.action_apply_weighbridge_weight()
        self.assertEqual(empty.line_ids.mapped('live_weight'), [600.0, 400.0])
        scaled = self._weighed_intake(1000.0, line_weights=(300.0, 300.0))  # scaled in proportion
        scaled.action_apply_weighbridge_weight()
        self.assertEqual(scaled.line_weight_total, 1000.0)
        self.assertEqual(scaled.line_ids.mapped('live_weight'), [500.0, 500.0])

    def test_20_weights_far_from_the_weighbridge_block_the_inspection(self):
        intake = self._weighed_intake(1000.0, line_weights=(700.0, 500.0))  # 20 % over
        intake.action_start_lairage()
        with self.assertRaises(UserError):
            self._complete(intake)
        intake.action_apply_weighbridge_weight()
        self._complete(intake)
        self.assertEqual(intake.state, 'inspected')

    def test_21_no_weighbridge_ticket_keeps_the_line_total(self):
        intake = self._intake(('fit', 'fit'))
        self.assertFalse(intake.weighbridge_weight)
        self.assertEqual(intake.total_live_weight, 800.0)
        with self.assertRaises(UserError):
            intake.action_apply_weighbridge_weight()

    def test_26_retaining_a_carcass_needs_a_reason_and_releases_nothing(self):
        carcass = self._carcass('RET-1')
        with self.assertRaises(UserError):
            carcass.action_retain()  # no reason
        carcass.rejection_reason_id = self._reason('reason_contamination')
        carcass.action_retain()
        self.assertEqual(carcass.state, 'retained')
        self.assertTrue(carcass.retained_datetime)
        self.assertFalse(carcass.lot_id)  # nothing in stock while it is retained
        with self.assertRaises(UserError):
            carcass.action_retain()  # only from awaiting inspection
        # the decision follows: passed
        carcass.inspection_result = 'passed'
        self._inspect(carcass)
        self.assertEqual(carcass.state, 'inspected')
        self.assertTrue(carcass.lot_id)

    def test_27_decision_checks(self):
        carcass = self._carcass('DEC-1', inspection_result='partial')
        with self.assertRaises(UserError):
            self._inspect(carcass)  # no reason
        carcass.rejection_reason_id = self._reason()
        with self.assertRaises(UserError):
            self._inspect(carcass)  # trimmed, but no rejected weight
        carcass.write({'inspection_result': 'passed', 'rejected_weight': 5.0})
        with self.assertRaises(UserError):
            self._inspect(carcass)  # a passed carcass has nothing rejected

    def test_28_cooking_only_carcass_is_stocked_with_a_restriction(self):
        carcass = self._carcass('COOK-1', inspection_result='cook_only',
                                rejection_reason_id=self._reason(), rejection_reason='Localized lesion')
        self._inspect(carcass)
        self.assertEqual(carcass.state, 'inspected')  # nothing was cut off, so no disposal step
        self.assertEqual(self._stock_qty(carcass.lot_id), 250.0)
        self.assertEqual(carcass.lot_id.fp_use_restriction, 'Cook only')
        self.assertFalse(carcass.hold_id)
        self.assertTrue(carcass.fp_ncr_id)

    def test_29_disposal_rules(self):
        carcass = self._carcass('DIS-1', inspection_result='partial', rejected_weight=10.0,
                                rejection_reason_id=self._reason())
        with self.assertRaises(UserError):
            self.env['carcass.disposal'].create({'carcass_id': carcass.id, 'weight': 10.0})  # not decided yet
        self._inspect(carcass)
        with self.assertRaises(ValidationError):
            self.env['carcass.disposal'].create({'carcass_id': carcass.id, 'weight': 0.0})
        record = self.env['carcass.disposal'].create({'carcass_id': carcass.id, 'weight': 10.0})
        with self.assertRaises(UserError):
            carcass.action_cancel()  # decided carcasses cannot be cancelled
        carcass.action_confirm_disposal()
        with self.assertRaises(UserError):
            record.unlink()  # finished
        with self.assertRaises(UserError):
            self.env['carcass.disposal'].create({'carcass_id': carcass.id, 'weight': 1.0})

    def test_30_unfinished_carcasses_block_switching_carcass_intake_off(self):
        self.company.write({'fp_livestock_enabled': False, 'fp_carcass_enabled': True})
        carcass = self._carcass('OFF-1', inspection_result='rejected', rejection_reason_id=self._reason())
        self._inspect(carcass)  # waiting for disposal
        with self.assertRaises(UserError):
            self.company.write({'fp_carcass_enabled': False})

    # ---- who may decide -------------------------------------------------------------------------------

    def _user(self, login, *xmlids):
        return self.env['res.users'].with_context(no_reset_password=True).create({
            'name': login, 'login': login, 'email': login + '@example.com', 'company_id': self.company.id,
            'company_ids': [Command.set(self.company.ids)],
            'group_ids': [Command.set([self.env.ref(x).id for x in xmlids])],
        })

    def test_31_only_an_inspector_can_decide_on_a_carcass(self):
        operator = self._user('weigh', 'fp_procurement.group_weighbridge_operator')
        inspector = self._user('vet', 'fp_procurement.group_carcass_inspector')
        carcass = self._carcass('RIGHTS-1', hot_weight=240.0)
        carcass.invalidate_recordset()
        op_carcass = carcass.with_user(operator)
        self.assertFalse(op_carcass.can_inspect)
        op_carcass.write({'grade': 'A', 'cold_weight': 236.0})  # weighing is the operator's job
        with self.assertRaises(AccessError):
            op_carcass.write({'inspection_result': 'passed'})
        with self.assertRaises(AccessError):
            op_carcass.action_retain()
        with self.assertRaises(AccessError):
            self._inspect(op_carcass)
        with self.assertRaises(AccessError):
            self.env['carcass.intake'].with_user(operator).create({
                'partner_id': self.vendor.id, 'hot_weight': 100.0, 'inspection_result': 'passed'})
        # the inspector can do the whole flow, including stock and the hold, with no other role
        vet = carcass.with_user(inspector)
        self.assertTrue(vet.can_inspect)
        vet.write({'inspection_result': 'partial', 'rejected_weight': 6.0,
                   'rejection_reason_id': self._reason()})
        self._inspect(vet)
        self.assertEqual(vet.state, 'disposal')
        # and can open the record afterwards: every linked record on the form is readable
        vet.invalidate_recordset()
        for name in ('partner_id', 'product_id', 'location_id', 'lot_id', 'hold_id', 'fp_ncr_id', 'inspector_id'):
            self.assertTrue(vet[name].display_name, name)
        self.assertTrue(vet.lot_status)
        self.env['carcass.disposal'].with_user(operator).create({'carcass_id': carcass.id, 'weight': 6.0})
        with self.assertRaises(AccessError):
            op_carcass.action_confirm_disposal()
        vet.action_confirm_disposal()
        self.assertEqual(carcass.state, 'inspected')
        self.assertEqual(carcass.hold_id.state, 'closed')

    def test_32_only_an_inspector_completes_the_health_check(self):
        operator = self._user('gate', 'fp_procurement.group_gate_guard')
        inspector = self._user('vet2', 'fp_procurement.group_carcass_inspector')
        intake = self._intake(('fit', 'fit'))
        intake.action_start_lairage()
        with self.assertRaises(AccessError):
            self._complete(intake, operator)
        with self.assertRaises(AccessError):
            intake.line_ids[0].with_user(operator).write({'health_check_result': 'rejected'})
        self._complete(intake, inspector)
        self.assertEqual(intake.state, 'inspected')

    # ---- animal rejections carry a reason -------------------------------------------------------------

    def test_33_rejected_animals_need_a_reason_which_goes_in_the_ncr(self):
        intake = self._intake(('fit', 'rejected', 'held', 'dead'))
        intake.action_start_lairage()
        with self.assertRaises(UserError):
            self._complete(intake)  # rejected and held-back animals have no reason
        rejected, held = intake.line_ids[1], intake.line_ids[2]
        self._give_reason(rejected, 'reason_animal_lameness', 'condemned')
        with self.assertRaises(UserError):
            self._complete(intake)  # the held one still has none
        self._give_reason(held, 'reason_animal_illness')
        self._complete(intake)  # the dead one needs no reason
        self.assertEqual(intake.state, 'inspected')
        self.assertIn('Lame or unable to walk', self._check_of(rejected).ncr_id.description)

    def test_34_reasons_are_offered_where_they_apply(self):
        Reason = self.env['carcass.rejection.reason']
        animal = Reason.search([('applies_to', 'in', ('animal', 'both'))])
        carcass = Reason.search([('applies_to', 'in', ('carcass', 'both'))])
        self.assertIn(self.env.ref('fp_procurement.reason_animal_lameness'), animal)
        self.assertNotIn(self.env.ref('fp_procurement.reason_animal_lameness'), carcass)
        self.assertIn(self.env.ref('fp_procurement.reason_localized_lesion'), carcass)
        self.assertNotIn(self.env.ref('fp_procurement.reason_localized_lesion'), animal)
        self.assertIn(self.env.ref('fp_procurement.reason_disease'), animal & carcass)

    # ---- cook-only lots cannot be delivered as they are ---------------------------------------------

    def test_35_cook_only_lot_cannot_be_delivered_or_invoiced(self):
        carcass = self._carcass('COOK-2', inspection_result='cook_only',
                                rejection_reason_id=self._reason(), rejection_reason='Localized lesion')
        self._inspect(carcass)
        lot = carcass.lot_id
        Lot = self.env['stock.lot']
        lot.fp_qa_state = 'released'  # QA released it, only the restriction is left
        self.assertEqual(lot.fp_status, 'released')
        with self.assertRaises(UserError):
            Lot.fp_assert_usable(lot, 'deliver')
        with self.assertRaises(UserError):
            Lot.fp_assert_usable(lot, 'invoice')
        Lot.fp_assert_usable(lot, 'consume')  # cooking it in production is allowed
        Lot.fp_assert_usable(lot, 'reserve')
        # a manager can continue for one delivery by giving a reason, and it is logged
        self.assertTrue(Lot.with_context(fp_override_reason='Customer cooks it').fp_assert_usable(lot, 'deliver'))
        self.assertTrue(self.env['fp.override'].search([('res_id', '=', lot.id)]))
        # an unrestricted lot is not affected
        plain = self._carcass('PLAIN-1', inspection_result='passed')
        self._inspect(plain)
        plain.lot_id.fp_qa_state = 'released'
        Lot.fp_assert_usable(plain.lot_id, 'deliver')

    # ---- findings report (optional) ---------------------------------------------------------------------

    def test_36_findings_report_is_off_until_switched_on(self):
        intake = self._intake(('fit', 'rejected', 'dead'))
        intake.action_start_lairage()
        self._give_reason(intake.line_ids[1], 'reason_animal_illness', 'condemned')
        self._complete(intake)
        self.assertFalse(self.company.fp_findings_report_enabled)
        with self.assertRaises(UserError):
            intake.action_print_findings()
        with self.assertRaises(UserError):
            intake.action_send_findings()
        self.company.fp_findings_report_enabled = True
        self.company.external_report_layout_id = self.env.ref('web.external_layout_standard')
        action = intake.action_print_findings()
        self.assertEqual(action['report_name'], 'fp_procurement.report_livestock_findings')
        compose = intake.action_send_findings()
        self.assertEqual(compose['res_model'], 'mail.compose.message')
        template = self.env['mail.template'].browse(compose['context']['default_template_id'])
        self.assertTrue(template.report_template_ids)
        self.assertEqual(template.model, 'livestock.intake')

    def test_37_findings_summary_and_pdf(self):
        intake = self._intake(('fit', 'rejected', 'dead'))
        intake.action_start_lairage()
        self._give_reason(intake.line_ids[1], 'reason_animal_illness', 'condemned')
        intake.line_ids[0].dead_count = 0
        self._complete(intake)
        intake.action_create_carcasses()
        carcass = intake.carcass_ids
        carcass.write({'hot_weight': 200.0, 'inspection_result': 'partial', 'rejected_weight': 20.0,
                       'rejection_reason_id': self._reason()})
        self._inspect(carcass)
        self.env['carcass.disposal'].create({'carcass_id': carcass.id, 'weight': 20.0})
        carcass.action_confirm_disposal()
        report = self.env['ir.actions.report']
        values = self.env['report.fp_procurement.report_livestock_findings']._get_report_values(intake.ids)
        summary = values['summaries'][intake.id]
        self.assertEqual((summary['received'], summary['fit'], summary['rejected'], summary['dead']), (3, 1, 1, 1))
        self.assertEqual(summary['rejected_weight'], 20.0)
        self.assertEqual(summary['rejected_weight_percent'], 10.0)
        html = report._render_qweb_html('fp_procurement.report_livestock_findings', intake.ids)[0]
        self.assertIn(b'Inspection Findings', html)
        self.assertIn(b'Signs of illness', html)
        carcass_html = report._render_qweb_html('fp_procurement.report_carcass_findings', carcass.ids)[0]
        self.assertIn(b'Disposal of the rejected part', carcass_html)

    def test_38_findings_summary_with_no_or_several_carcasses(self):
        Report = self.env['report.fp_procurement.report_livestock_findings']
        # an intake whose animals were all rejected has no carcass records at all
        intake = self._intake(('rejected',))
        intake.action_start_lairage()
        self._give_reason(intake.line_ids, 'reason_animal_lameness', 'condemned')
        self._complete(intake)
        summary = Report._get_report_values(intake.ids)['summaries'][intake.id]
        self.assertEqual((summary['carcass_weight'], summary['rejected_weight_percent']), (0, 0.0))
        self.env['ir.actions.report']._render_qweb_html('fp_procurement.report_livestock_findings', intake.ids)
        # several carcasses add up
        intake = self._intake(('fit', 'fit'))
        intake.action_start_lairage()
        self._complete(intake)
        intake.action_create_carcasses()
        first, second = intake.carcass_ids
        first.write({'hot_weight': 200.0, 'cold_weight': 196.0})
        second.write({'hot_weight': 100.0})
        summary = Report._get_report_values(intake.ids)['summaries'][intake.id]
        self.assertEqual(summary['carcass_weight'], 296.0)

    # ---- the health check is a QC check, done before the inspection ---------------------------------------

    def _vet(self):
        return self._user('vet_qc', 'fp_procurement.group_carcass_inspector')

    def _batch_checks(self, intake):
        return intake.qc_check_ids.sorted('id')

    def _pass_tests(self, check):
        check.line_ids.write({'result_select': 'pass'})

    def _decide(self, check, result, reason=None, outcome=None):
        """Validate a health check whose tests gave the result, choosing the result like the wizard does."""
        check.write({'health_result': result, 'rejection_reason_id': reason.id if reason else False,
                     'outcome': outcome or False})
        self._run_tests(check)
        check.action_validate()

    def test_40_lairage_makes_a_health_check_for_every_batch(self):
        intake = self._intake(('pending', 'pending'))
        self.assertTrue(intake.qc_template_id)  # the latest live animal template
        intake.action_start_lairage()
        checks = self._batch_checks(intake)
        self.assertEqual(len(checks), 2)
        self.assertEqual(checks.livestock_line_id, intake.line_ids)
        for check in checks:
            self.assertEqual(check.check_type, 'livestock')
            self.assertEqual(check.product_id, self.order.order_line.product_id)  # the ordered animal
            self.assertEqual(len(check.line_ids), len(intake.qc_template_id.line_ids))
        self.assertEqual(intake.line_ids[0].qc_check_id, checks[0])
        with self.assertRaises(UserError):  # no test result is entered yet
            checks[0].action_validate()

    def test_41_inspection_waits_for_every_health_check(self):
        intake = self._intake(('pending', 'pending'))
        intake.action_start_lairage()
        with self.assertRaises(UserError):
            intake.action_complete_health_check()
        first, second = self._batch_checks(intake)
        self._pass_tests(first)
        first.action_validate()
        with self.assertRaises(UserError):  # the second batch is not done
            intake.action_complete_health_check()
        self._pass_tests(second)
        self.assertEqual(intake.state, 'lairage')  # one batch is still to do
        second.action_validate()
        self.assertEqual(intake.state, 'inspected')  # the last check moved the animals on by itself

    def test_42_every_test_passing_gives_fit_for_processing(self):
        intake = self._intake(('pending', 'pending'))
        intake.action_start_lairage()
        for check in self._batch_checks(intake):
            self._pass_tests(check)
            check.action_validate()  # no question asked
            self.assertEqual((check.state, check.health_result), ('pass', 'fit'))
            self.assertFalse(check.ncr_id)
        self.assertEqual(set(intake.line_ids.mapped('health_check_result')), {'fit'})  # the animal tab follows

    def test_43_every_test_failing_gives_rejected_with_ncr_and_capa_by_the_hold_reason(self):
        hold_reason = self.env.ref('fp_procurement.hold_reason_livestock_health_failed')
        lame = self.env.ref('fp_procurement.reason_animal_lameness')
        for creates_capa in (True, False):
            hold_reason.creates_capa = creates_capa
            intake = self._intake(('pending',))
            intake.action_start_lairage()
            check = intake.qc_check_id
            check.line_ids.write({'result_select': 'fail'})
            action = check.action_validate()  # the result and reason are asked
            self.assertEqual(action['res_model'], 'livestock.health.result.wizard')
            wizard = self.env[action['res_model']].browse(action['res_id'])
            self.assertTrue(wizard.all_failed)
            self.assertEqual(wizard.health_result, 'rejected')
            with self.assertRaises(UserError):  # the reason and outcome are needed
                wizard.action_confirm()
            wizard.write({'rejection_reason_id': lame.id, 'outcome': 'condemned'})
            wizard.action_confirm()
            self.assertEqual((check.state, check.health_result), ('fail', 'rejected'))
            self.assertEqual(check.hold_ids.reason_id, hold_reason)
            capas = self.env['fp.capa'].search([('ncr_id', '=', check.ncr_id.id)])
            self.assertEqual(len(capas), 1 if creates_capa else 0)
            self.assertEqual(check.capa_count, len(capas))
            line = intake.line_ids
            self.assertEqual((line.health_check_result, line.rejection_reason_id, line.outcome),
                             ('rejected', lame, 'condemned'))

    def test_43b_failed_vehicle_inspection_opens_one_capa_with_its_details(self):
        self.env['fp.hold.reason'].search([('code', '=', 'vehicle_inspection_failed')]).write(
            {'creates_ncr': True, 'creates_capa': True})
        gate = self.env['gate.entry'].create({
            'vehicle_number': 'KL-43', 'driver_name': 'Driver', 'partner_id': self.vendor.id})
        gate._fp_create_inspection(silent=True)
        check = gate.inspection_ids
        check.line_ids.write({'result_select': 'fail'})
        check.action_validate()
        capa = self.env['fp.capa'].search([('ncr_id', '=', check.ncr_id.id)])
        self.assertEqual(len(capa), 1)
        self.assertEqual((capa.check_id, capa.partner_id), (check, self.vendor))
        self.assertTrue(capa.corrective_action)

    def test_44_mixed_results_ask_for_held_rejected_or_dead_with_the_reason(self):
        illness = self.env.ref('fp_procurement.reason_animal_illness')
        intake = self._intake(('pending', 'pending', 'pending'))
        intake.action_start_lairage()
        held, rejected, dead = self._batch_checks(intake)
        for check in (held, rejected, dead):
            check.line_ids.write({'result_select': 'pass'})
            check.line_ids[0].result_select = 'fail'  # some pass, some fail
        action = held.action_validate()
        wizard = self.env[action['res_model']].browse(action['res_id'])
        self.assertFalse(wizard.all_failed)
        wizard.health_result = 'held'
        with self.assertRaises(UserError):  # held needs a reason
            wizard.action_confirm()
        wizard.rejection_reason_id = illness
        wizard.action_confirm()
        self.assertEqual((held.state, held.health_result), ('fail', 'held'))
        rejected.write({'health_result': 'rejected', 'rejection_reason_id': illness.id, 'outcome': 'separate_slaughter'})
        rejected.action_validate()
        dead.write({'health_result': 'dead'})
        dead.action_validate()
        self.assertEqual(dead.ncr_id.severity, 'major')  # arrived dead
        self.assertEqual(intake.line_ids.mapped('health_check_result'), ['held', 'rejected', 'dead'])
        self.assertEqual(intake.line_ids[1].outcome, 'separate_slaughter')
        self.assertEqual(intake.state, 'inspected')

    def test_45_batches_with_different_quantities(self):
        intake = self.env['livestock.intake'].create({
            'partner_id': self.vendor.id, 'purchase_id': self.order.id, 'species': 'poultry', 'declared_count': 1000,
            'line_ids': [Command.create({'tag_number': 'PB-1', 'animal_count': 520, 'live_weight': 900.0,
                                         'dead_count': 6}),
                         Command.create({'tag_number': 'PB-2', 'animal_count': 480, 'live_weight': 800.0,
                                         'dead_count': 3})],
        })
        intake.action_start_lairage()
        for check in self._batch_checks(intake):
            self._pass_tests(check)
            check.action_validate()
        self.assertEqual(intake.line_ids.mapped('dead_count'), [6, 3])
        self.assertEqual(intake.dead_count, 9)

    def test_46_animals_added_in_lairage_get_their_own_check(self):
        intake = self._intake(('pending',))
        intake.action_start_lairage()
        intake.write({'line_ids': [Command.create({'tag_number': 'LATE-1', 'live_weight': 400.0})]})
        self.assertEqual(len(intake.qc_check_ids), 2)
        self.assertEqual(intake.qc_check_ids.livestock_line_id, intake.line_ids)

    def test_47_the_inspector_does_the_health_check_others_cannot(self):
        intake = self._intake(('pending',))
        intake.action_start_lairage()
        check = intake.qc_check_id
        operator = self._user('gate_qc', 'fp_procurement.group_gate_guard')
        with self.assertRaises(AccessError):
            check.with_user(operator).write({'health_result': 'fit'})
        vet = self._vet()
        self._pass_tests(check)
        check.with_user(vet).action_validate()
        self.assertEqual((check.state, check.health_result), ('pass', 'fit'))

    # ---- animal products and the carcass inspection check -----------------------------------------------

    def test_50_animal_intake_only_for_a_purchase_of_animals(self):
        animal = self.env['product.product'].create({'name': 'Bull', 'fp_is_animal': True})
        milk = self.env['product.product'].create({'name': 'Milk 50'})
        for plate, (product, expected) in enumerate(((milk, False), (animal, True))):
            po = self.env['purchase.order'].create({
                'partner_id': self.vendor.id,
                'order_line': [Command.create({'product_id': product.id, 'product_qty': 1, 'price_unit': 1})]})
            entry = self.env['gate.entry'].create({
                'vehicle_number': 'KA50%s' % plate, 'driver_name': 'D', 'partner_id': self.vendor.id, 'purchase_id': po.id})
            self.assertEqual(entry.fp_has_animal, expected)
            if expected:
                self.assertEqual(entry.action_open_livestock_intake()['res_model'], 'livestock.intake')
            else:
                with self.assertRaises(UserError):
                    entry.action_open_livestock_intake()

    def _new_carcass(self, **vals):
        return self.env['carcass.intake'].create(dict({
            'partner_id': self.vendor.id, 'carcass_number': 'C-%s' % self.env['carcass.intake'].search_count([]),
            'hot_weight': 250.0}, **vals))

    def test_51_carcass_gets_an_inspection_check_that_gates_the_decision(self):
        carcass = self._new_carcass()
        check = carcass.qc_check_id
        self.assertEqual(check.check_type, 'carcass')
        self.assertTrue(check.line_ids)
        carcass.inspection_result = 'passed'
        with self.assertRaises(UserError):  # the check is not done
            carcass.action_complete_inspection()
        check.line_ids.write({'result_select': 'pass'})
        carcass.inspection_result = 'pending'
        check.action_validate()
        self.assertEqual(carcass.inspection_result, 'passed')  # a passed check passes the carcass at once
        self.assertEqual(carcass.state, 'inspected')  # and completes it, with its lot
        self.assertEqual(self._stock_qty(carcass.lot_id), 250.0)
        self.assertEqual(carcass.inspector_id, self.env.user)
        # not weighed yet: completed when the weight is entered
        carcass = self._new_carcass(hot_weight=0.0)
        self._pass_tests(carcass.qc_check_id)
        carcass.qc_check_id.action_validate()
        self.assertEqual((carcass.state, carcass.inspection_result), ('draft', 'passed'))
        carcass.hot_weight = 120.0
        self.assertEqual((carcass.state, carcass.lot_id.name), ('inspected', carcass.carcass_number))
        self.assertFalse(check.ncr_id)

    def test_52_failed_carcass_check_raises_ncr_and_capa_by_the_hold_reason(self):
        reason = self.env.ref('fp_procurement.hold_reason_carcass_inspection_failed')
        for creates_capa in (True, False):
            reason.creates_capa = creates_capa
            carcass = self._new_carcass()
            check = carcass.qc_check_id
            check.line_ids.write({'result_select': 'pass'})
            check.line_ids[0].result_select = 'fail'
            action = check.action_validate()
            self.assertEqual(action['res_model'], 'carcass.check.result.wizard')  # failed: the decision is asked
            self.assertEqual(check.state, 'draft')
            wizard = self.env[action['res_model']].browse(action['res_id'])
            wizard.write({'inspection_result': 'cook_only',
                          'rejection_reason_id': self.env.ref('fp_procurement.reason_localized_lesion').id})
            wizard.action_confirm()
            self.assertEqual(carcass.inspection_result, 'cook_only')
            self.assertEqual(check.state, 'fail')
            self.assertEqual(check.hold_ids.reason_id, reason)
            self.assertEqual(carcass.fp_ncr_id, check.ncr_id)
            self.assertEqual(len(self.env['fp.capa'].search([('ncr_id', '=', check.ncr_id.id)])),
                             1 if creates_capa else 0)
            self.assertEqual(carcass.state, 'inspected')  # completed with the decision
            self.assertEqual(carcass.lot_id.fp_use_restriction, 'Cook only')
            self.assertEqual(carcass.fp_ncr_id, check.ncr_id)  # one NCR, not a second one

    def test_53_specification_types_follow_the_animal_product(self):
        Spec = self.env['fp.quality.spec']
        animal = self.env['product.product'].create({'name': 'Cow 53', 'fp_is_animal': True})
        plain = self.env['product.product'].create({'name': 'Flour 53', 'fp_is_ingredient': True})
        meat = self.env['product.product'].create({'name': 'Beef 53', 'fp_is_meat': True})
        fits = {'livestock': animal, 'carcass': animal | meat, 'receipt': animal | meat | plain}
        for spec_type, products in fits.items():
            for product in animal | meat | plain:
                if product in products:
                    Spec.create({'title': 'A', 'product_id': product.id, 'spec_type': spec_type})
                else:
                    with self.assertRaises(ValidationError):
                        Spec.create({'title': 'A', 'product_id': product.id, 'spec_type': spec_type})
        with Form(Spec) as form:  # the product is optional
            form.title = 'E'
            form.spec_type = 'carcass'
        self.assertFalse(form.record.product_id)
        Spec.create({'title': 'D', 'product_id': plain.id, 'spec_type': 'receipt'})

    def test_54_weights_off_keep_the_intake_in_lairage_with_a_note(self):
        intake = self._weighed_intake(1000.0, line_weights=(700.0, 500.0))  # 20 % over the weighbridge
        intake.action_start_lairage()
        for check in intake.qc_check_ids:
            self._pass_tests(check)
            check.action_validate()
        self.assertEqual(intake.state, 'lairage')  # not moved on: the weights have to be put right first
        self.assertIn('not moved to Inspected', ' '.join(intake.message_ids.mapped(lambda m: m.body or '')))

    def test_55_create_gate_entry_wizard_makes_one_entry_per_vehicle(self):
        milk = self.env['product.product'].create({'name': 'Milk 55'})
        po = self.env['purchase.order'].create({
            'partner_id': self.vendor.id,
            'order_line': [Command.create({'product_id': milk.id, 'product_qty': 10, 'price_unit': 1})]})
        po.button_confirm()
        entry = self.env['gate.entry'].create({
            'vehicle_number': 'TN55ZZ0000', 'driver_name': 'X', 'partner_id': self.vendor.id, 'purchase_id': po.id})
        check = self.env['fp.quality.check'].sudo().create({
            'check_type': 'vehicle', 'gate_entry_id': entry.id})
        ncr = self.env['fp.ncr'].sudo().create({'description': 'Dirty truck', 'source': 'test'})
        check.ncr_id = ncr
        with self.assertRaises(UserError):  # the order has an open NCR
            po.action_create_gate_entry()
        capa = self.env['fp.capa'].sudo().create({'title': 'Fix', 'description': 'Fix', 'ncr_id': ncr.id})
        ncr.sudo().state = 'closed'
        with self.assertRaises(UserError):  # the NCR is closed, its CAPA is still open
            po.action_create_gate_entry()
        capa.sudo().state = 'closed'
        entry.sudo().state = 'cancelled'
        action = po.action_create_gate_entry()
        wizard = self.env[action['res_model']].browse(action['res_id'])
        self.assertEqual(wizard.vehicle_count, 1)
        wizard.vehicle_count = 2
        wizard._onchange_vehicle_count()
        self.assertEqual(len(wizard.line_ids), 2)
        wizard.line_ids[0].write({'vehicle_number': 'tn 55 aa 0001', 'driver_name': 'Ravi'})
        with self.assertRaises(UserError):  # the second vehicle is not entered
            wizard.action_confirm()
        wizard.line_ids[1].write({'vehicle_number': 'TN55AA0001', 'driver_name': 'Mani'})
        with self.assertRaises(UserError):  # the same vehicle twice
            wizard.action_confirm()
        wizard.line_ids[1].vehicle_number = 'TN55AA0002'
        result = wizard.action_confirm()
        entries = self.env['gate.entry'].search(result['domain'])
        self.assertEqual({e.vehicle_number: e.driver_name for e in entries},
                         {'TN55AA0001': 'Ravi', 'TN55AA0002': 'Mani'})  # upper case, no spaces
        self.assertEqual(entries.mapped('purchase_id'), po)
        self.assertEqual(entries.mapped('declared_qty'), [5.0, 5.0])

    def test_56_settings_decide_the_specification_types_of_animals_and_meat(self):
        Spec = self.env['fp.quality.spec']
        meat = self.env['product.product'].create({'name': 'Beef 56', 'fp_is_meat': True})
        animal = self.env['product.product'].create({'name': 'Cow 56', 'fp_is_animal': True})
        Spec.create({'title': 'M', 'product_id': meat.id, 'spec_type': 'carcass'})
        for spec_type in ('livestock', 'carcass'):
            Spec.create({'title': 'A', 'spec_type': spec_type})
        with self.assertRaises(ValidationError):  # not both flags
            animal.product_tmpl_id.fp_is_meat = True
        param = self.env['fp.qc.parameter'].create({'name': 'P56', 'code': 'P56'})
        self.company.write({'fp_livestock_enabled': False})  # carcass intake stays on
        with self.assertRaises(ValidationError):
            Spec.create({'title': 'A2', 'spec_type': 'livestock'})
        with self.assertRaises(ValidationError):
            self.env['product.product'].create({'name': 'Cow 56b', 'fp_is_animal': True})
        with self.assertRaises(ValidationError):
            param.is_livestock_check = True
        param.is_carcass_check = True
        Spec.create({'title': 'M3', 'spec_type': 'carcass'})

    def test_57_meat_purchase_gets_a_carcass_button_and_features_drive_the_hold_reasons(self):
        meat = self.env['product.product'].create({'name': 'Beef 57', 'fp_is_meat': True})
        po = self.env['purchase.order'].create({
            'partner_id': self.vendor.id,
            'order_line': [Command.create({'product_id': meat.id, 'product_qty': 5, 'price_unit': 1})]})
        entry = self.env['gate.entry'].create({
            'vehicle_number': 'TN57AA0001', 'driver_name': 'D', 'partner_id': self.vendor.id, 'purchase_id': po.id})
        self.assertTrue(entry.fp_has_meat and not entry.fp_has_animal)
        action = entry.action_open_carcass_intake()
        self.assertEqual(action['context']['default_product_id'], meat.id)
        self.assertEqual(action['context']['default_gate_entry_id'], entry.id)
        carcass = self.env['carcass.intake'].create({
            'partner_id': self.vendor.id, 'carcass_number': 'C-57', 'hot_weight': 100.0, 'gate_entry_id': entry.id})
        self.assertEqual(entry.carcass_count, 1)
        self.assertEqual(entry.action_open_carcass_intake()['res_id'], carcass.id)
        other = self.env['gate.entry'].create({
            'vehicle_number': 'TN57AA0002', 'driver_name': 'D', 'partner_id': self.vendor.id})
        with self.assertRaises(UserError):  # no meat product on the order
            other.action_open_carcass_intake()
        health = self.env.ref('fp_procurement.hold_reason_livestock_health_failed')
        inspection = self.env.ref('fp_procurement.hold_reason_carcass_inspection_failed')
        self.assertTrue(health.active and inspection.active)
        carcass.action_cancel()
        self.company.write({'fp_livestock_enabled': False})  # carcass intake stays on
        self.assertFalse(health.active)
        self.assertTrue(inspection.active)
        self.company.write({'fp_livestock_enabled': True})
        self.assertTrue(health.active)

    def test_58a_templates_take_the_type_of_the_specification(self):
        types = self.env['fp.quality.spec']._fields['spec_type'].selection
        for model in ('fp.quality.test.template', 'fp.quality.check'):
            self.assertEqual(self.env[model]._fields['check_type'].selection, types)
        # In-process and Finished Goods are offered with the production module only
        for model, name in (('fp.quality.spec', 'spec_type'), ('fp.quality.test.template', 'check_type'),
                            ('fp.quality.check', 'check_type'), ('fp.quality.trigger', 'check_type')):
            offered = dict(self.env[model].fields_get([name])[name]['selection'])
            self.assertIn('receipt', offered)
            self.assertEqual({'in_process', 'finished'} & set(offered),
                             {'in_process', 'finished'} if 'fp.process.stage' in self.env else set())
        product = self.env['product.product'].create({'name': 'Biscuit 58', 'fp_is_food': True})
        template = self._spec_template('receipt', product)
        self.assertEqual((template.check_type, template.product_id), ('receipt', product))
        # another specification on the template, or another type on the specification: the template follows
        template.spec_id = self.env['fp.quality.spec'].create({'title': 'C', 'spec_type': 'carcass'})
        self.assertEqual((template.check_type, template.blocking), ('carcass', False))
        template.spec_id.spec_type = 'receipt'
        self.assertEqual((template.check_type, template.blocking), ('receipt', True))

    def test_58_types_and_flags_of_unused_features_are_hidden(self):
        def offered():
            types = [set(dict(self.env[model].fields_get([name])[name]['selection'])) & {'livestock', 'carcass'}
                     for model, name in (('fp.quality.spec', 'spec_type'), ('fp.quality.test.template', 'check_type'))]
            self.assertEqual(types[0], types[1])
            return types[0]

        def hidden(view_type, attribute):
            arch = etree.fromstring(self.env['fp.qc.parameter'].get_view(view_type=view_type)['arch'])
            return {node.get('name') for node in arch.iter('field') if node.get(attribute) in ('1', 'True')
                    } & {'is_livestock_check', 'is_carcass_check'}

        for livestock, carcass, types, flags in (
                (True, True, {'livestock', 'carcass'}, set()),
                (False, True, {'carcass'}, {'is_livestock_check'}),
                (False, False, set(), {'is_livestock_check', 'is_carcass_check'})):
            self.company.write({'fp_livestock_enabled': livestock, 'fp_carcass_enabled': carcass})
            self.assertEqual(offered(), types)
            self.assertEqual(hidden('form', 'invisible'), flags)
            self.assertEqual(hidden('list', 'column_invisible'), flags)

    def test_58b_products_parameters_and_templates_follow_the_features(self):
        product = self.env['product.template'].create({'name': 'P58'})
        params = {kind: self.env.ref(f'fp_procurement.qc_param_{name}') for kind, name in (
            ('livestock', 'livestock_gait'), ('carcass', 'carcass_chill'), ('vehicle', 'vehicle_load'))}
        templates = self.templates
        for livestock, carcass in ((True, True), (False, True), (False, False), (True, True)):
            self.company.write({'fp_livestock_enabled': livestock, 'fp_carcass_enabled': carcass})
            product.invalidate_recordset()  # every page load reads the settings again
            self.assertEqual((product.fp_livestock_enabled, product.fp_carcass_enabled), (livestock, carcass))
            self.assertEqual({k: p.active for k, p in params.items()},
                             {'livestock': livestock, 'carcass': carcass, 'vehicle': True})
            self.assertEqual({k: t.active for k, t in templates.items()},
                             {'livestock': livestock, 'carcass': carcass})
        params['carcass'].active = False  # archived by the user while the feature is on: stays archived
        self.company.write({'fp_livestock_enabled': False, 'fp_carcass_enabled': True})
        self.assertFalse(params['carcass'].active)
        for view in ('product.product_template_form_view', 'product.product_normal_form_view'):
            record = self.env.ref(view)
            arch = etree.fromstring(self.env[record.model].get_view(record.id, 'form')['arch'])
            for name, field in (('animal_option', 'fp_livestock_enabled'), ('meat_option', 'fp_carcass_enabled')):
                self.assertIn(f'not {field}', arch.find(f".//span[@name='{name}']").get('invisible'))

    def test_59_a_cancelled_carcass_is_not_opened_from_the_gate_entry(self):
        entry = self.env['gate.entry'].create({
            'vehicle_number': 'TN59AA0001', 'driver_name': 'D', 'partner_id': self.vendor.id})
        first, second = self.env['carcass.intake'].create([
            {'partner_id': self.vendor.id, 'carcass_number': number, 'hot_weight': 100.0, 'gate_entry_id': entry.id}
            for number in ('C-59A', 'C-59B')])
        for cancelled, kept in ((first, second), (second, first)):
            (first | second).write({'state': 'draft'})
            cancelled.action_cancel()
            self.assertEqual(entry.action_open_carcass_intake()['res_id'], kept.id)

    def test_60_both_features_are_switched_off_in_one_save_of_the_settings(self):
        for names in (('fp_carcass_enabled', 'fp_livestock_enabled'), ('fp_livestock_enabled', 'fp_carcass_enabled')):
            self.company.write({'fp_livestock_enabled': True})
            self.env['res.config.settings'].create(dict.fromkeys(names, False)).execute()
            self.assertFalse(self.company.fp_carcass_enabled or self.company.fp_livestock_enabled)
        self.company.write({'fp_livestock_enabled': True})
        self._intake(('fit',))
        with self.assertRaises(UserError):  # an open intake still stops it
            self.env['res.config.settings'].create(dict.fromkeys(names, False))

    def _order_of(self, *products):
        order = self.env['purchase.order'].create({
            'partner_id': self.vendor.id,
            'order_line': [Command.create({'product_id': p.id, 'product_qty': 2, 'price_unit': 1}) for p in products]})
        order.button_confirm()
        return order

    def test_61_without_gate_entry_the_order_starts_the_intakes(self):
        animal, meat, plain = self.env['product.product'].create([
            {'name': 'Cow 61', 'fp_is_animal': True}, {'name': 'Beef 61', 'fp_is_meat': True}, {'name': 'Salt 61'}])
        orders = [self._order_of(animal), self._order_of(meat), self._order_of(plain), self._order_of(animal, meat)]

        def offered():
            return [(o.fp_can_create_livestock, o.fp_can_create_carcass) for o in orders]

        self.assertEqual(offered(), [(False, False)] * 4)  # with gate entries, not before a vehicle arrived
        with self.assertRaises(UserError):
            orders[0].action_fp_create_livestock()
        self.company.fp_gate_entry_enabled = False
        self.assertEqual(offered(), [(True, False), (False, True), (False, False), (True, True)])
        self.company.fp_livestock_enabled = False
        self.assertEqual(offered(), [(False, False), (False, True), (False, False), (False, True)])
        self.company.fp_carcass_enabled = False
        self.assertEqual(offered(), [(False, False)] * 4)
        self.company.fp_livestock_enabled = True

        # both on one order: the animals become carcasses, the bought meat is entered next to them
        order = orders[3]
        draft = self._order_of(animal)
        draft.button_cancel()
        self.assertFalse(draft.fp_can_create_livestock)
        action = order.action_fp_create_livestock()
        with Form(self.env[action['res_model']].with_context(action['context'])) as form:
            self.assertEqual((form.partner_id, form.purchase_id), (self.vendor, order))
            form.declared_count = 1
            with form.line_ids.new() as line:
                line.tag_number = 'TAG61'
                line.live_weight = 400.0
        intake = form.record
        self.assertEqual(intake.purchase_id, order)
        self.assertEqual((order.fp_livestock_intake_count, order.fp_can_create_livestock), (1, False))
        self.assertEqual(order.action_fp_view_livestock()['res_id'], intake.id)
        intake.action_start_lairage()
        self._pass_tests(intake.qc_check_ids)
        intake.qc_check_ids.action_validate()
        self.assertEqual(intake.state, 'inspected')
        intake.action_create_carcasses()
        self.assertEqual(intake.carcass_ids.purchase_id, order)
        self.assertEqual((order.fp_carcass_count, order.fp_can_create_carcass), (1, True))
        action = order.action_fp_create_carcass()
        with Form(self.env[action['res_model']].with_context(action['context'])) as form:
            self.assertEqual((form.purchase_id, form.product_id), (order, meat))
            form.hot_weight = 200.0
        self.assertEqual((order.fp_carcass_count, order.fp_can_create_carcass), (2, False))
        self.assertEqual(self.env['carcass.intake'].search(order.action_fp_view_carcasses()['domain']), order.fp_carcass_ids)
        form.record.action_cancel()
        self.assertTrue(order.fp_can_create_carcass)  # a cancelled one can be made again
        self.assertRegex(order._fp_receive_blockers()[0], 'TAG61')  # the carcass of the animal is not inspected
        self._finish_carcasses(intake)
        self.assertFalse(order._fp_receive_blockers())

    def test_62_the_order_of_a_gate_entry_goes_to_its_intakes(self):
        meat = self.env['product.product'].create({'name': 'Beef 62', 'fp_is_meat': True})
        order = self._order_of(meat)
        entry = self.env['gate.entry'].create({
            'vehicle_number': 'TN62AA0001', 'driver_name': 'D', 'partner_id': self.vendor.id, 'purchase_id': order.id})
        carcass = self.env['carcass.intake'].create({
            'partner_id': self.vendor.id, 'carcass_number': 'C-62', 'hot_weight': 100.0, 'gate_entry_id': entry.id})
        self.assertEqual(carcass.purchase_id, order)
        self.assertEqual(order.fp_carcass_count, 1)

    def test_63_a_purchasing_user_without_intake_access_opens_the_order(self):
        animal = self.env['product.product'].create({'name': 'Cow 63', 'fp_is_animal': True})
        order = self._order_of(animal)
        self.company.fp_gate_entry_enabled = False
        user = self.env['res.users'].create({
            'name': 'Buyer 63', 'login': 'buyer63', 'group_ids': [Command.set([self.env.ref('purchase.group_purchase_user').id])]})
        form = Form(order.with_user(user))
        self.assertEqual(form.partner_id, self.vendor)
        self.assertTrue(order.with_user(user).fp_can_create_livestock)

    def _close_issues(self, order):
        """The goods wait for the open NCR and CAPA of the order; then they are closed."""
        with self.assertRaisesRegex(UserError, 'open quality issues: NCR'):
            order.action_fp_receive()
        carcasses = order.fp_carcass_ids | order.fp_livestock_intake_ids.carcass_ids
        checks = carcasses.qc_check_ids | order.fp_livestock_intake_ids.qc_check_ids | order.gate_entry_ids.inspection_ids
        ncrs = (checks.ncr_id | carcasses.fp_ncr_id).sudo()
        ncrs.state = 'closed'
        capas = self.env['fp.capa'].sudo().search([('ncr_id', 'in', ncrs.ids), ('state', '!=', 'closed')])
        if capas:
            with self.assertRaisesRegex(UserError, 'open quality issues: CAPA'):
                order.action_fp_receive()
            capas.state = 'closed'

    def _finish_carcasses(self, intake):
        """The animals of an inspected intake become carcasses that pass their inspection."""
        intake.action_create_carcasses()
        intake.carcass_ids.hot_weight = 100.0
        for check in intake.carcass_ids.qc_check_ids.filtered(lambda c: c.state == 'draft'):
            self._pass_tests(check)
            check.action_validate()
        self.assertEqual(set(intake.carcass_ids.mapped('state')), {'inspected'})

    def _receive_answer(self, order):
        """What the Receive button gives: the question of the wizard, or the receipt."""
        action = order.action_fp_receive()
        if action['res_model'] != 'purchase.carcass.wizard':
            return None
        return self.env[action['res_model']].browse(action['res_id'])

    def test_64_receive_asks_if_meat_needs_a_carcass_and_waits_for_its_inspection(self):
        self.company.fp_gate_entry_enabled = False
        meat, plain = self.env['product.product'].create([
            {'name': 'Beef 64', 'fp_is_meat': True, 'is_storable': True, 'tracking': 'lot'}, {'name': 'Salt 64', 'is_storable': True}])
        self.assertIsNone(self._receive_answer(self._order_of(plain)))

        # not needed: the receipt opens, and it is not asked again
        order = self._order_of(meat)
        self.assertEqual(self._receive_answer(order).action_receive()['res_model'], 'stock.picking')
        self.assertTrue(order.fp_carcass_not_needed)
        self.assertFalse(order.picking_ids.move_line_ids.lot_id)  # the user enters it
        self.assertIsNone(self._receive_answer(order))

        # needed: received only after the check passed
        def carcass_of(order):
            action = self._receive_answer(order).action_create_carcass()
            with Form(self.env[action['res_model']].with_context(action['context'])) as form:
                form.hot_weight = 100.0
            return form.record

        order = self._order_of(meat)
        carcass = carcass_of(order)
        self.assertEqual((carcass.purchase_id, carcass.product_id), (order, meat))
        check = carcass.qc_check_id
        self.assertEqual(check.product_id, meat)
        self.assertTrue(check.line_ids)
        with self.assertRaisesRegex(UserError, check.name):
            order.action_fp_receive()
        self._pass_tests(check)
        check.action_validate()
        self.assertEqual(carcass.state, 'inspected')
        self.assertFalse(carcass.lot_id or self.env['stock.lot'].search([('product_id', '=', meat.id)]))
        self.assertFalse(meat.qty_available)  # no lot and no stock from the inspection
        picking = order.picking_ids
        self.assertFalse(picking.move_line_ids.lot_id or picking.move_line_ids.lot_name)
        picking.move_line_ids.lot_name = 'MY-LOT'
        picking.move_ids.picked = True
        picking.button_validate()
        self.assertEqual((picking.state, meat.qty_available), ('done', 2.0))  # in stock once
        self.assertEqual((carcass.lot_id.name, check.lot_id), ('MY-LOT', carcass.lot_id))

        # rejected: not received; trimmed or cooking only: accepted
        for result, received in (('rejected', False), ('cook_only', True)):
            order = self._order_of(meat)
            check = carcass_of(order).qc_check_id
            check.line_ids.write({'result_select': 'fail'})
            action = check.action_validate()
            wizard = self.env[action['res_model']].browse(action['res_id'])
            wizard.write({'inspection_result': result,
                          'rejection_reason_id': self.env.ref('fp_procurement.reason_localized_lesion').id})
            wizard.action_confirm()
            if received:
                self._close_issues(order)
                self.assertIsNone(self._receive_answer(order))
            else:
                with self.assertRaisesRegex(UserError, 'not Inspected yet'):  # still to be disposed of
                    order.action_fp_receive()
                carcass = check.carcass_id
                self.env['carcass.disposal'].create({'carcass_id': carcass.id, 'weight': 100.0})
                carcass.action_confirm_disposal()
                # inspected is done, failed or passed: the receipt opens, with nothing to receive
                self._close_issues(order)
                self.assertIsNone(self._receive_answer(order))
                self.assertEqual(order.picking_ids.move_ids.quantity, 0.0)
                self.assertEqual((order.picking_ids.button_validate(), order.picking_ids.state), (True, 'cancel'))

        self.company.write({'fp_livestock_enabled': False})
        self.env['carcass.intake'].search([('state', 'in', ('draft', 'retained', 'disposal'))]).write({'state': 'cancel'})
        self.company.fp_carcass_enabled = False
        self.assertIsNone(self._receive_answer(self._order_of(meat)))  # feature off: nothing asked

    def test_65_with_gate_entries_the_order_starts_the_intakes_of_each_vehicle(self):
        animal, meat = self.env['product.product'].create([
            {'name': 'Cow 65', 'fp_is_animal': True}, {'name': 'Beef 65', 'fp_is_meat': True}])
        orders = self._order_of(animal), self._order_of(meat)
        for number, order in enumerate(orders, 1):
            entries = self.env['gate.entry'].create([{
                'vehicle_number': f'TN65AA00{number}{n}', 'driver_name': 'D', 'partner_id': self.vendor.id,
                'purchase_id': order.id} for n in (1, 2)])
            self.assertFalse(order.fp_can_create_livestock or order.fp_can_create_carcass)
            entries.write({'state': 'weighing', 'inspection_skipped': True})
            order.invalidate_recordset()
            self.assertEqual((order.fp_can_create_livestock, order.fp_can_create_carcass),
                             (order == orders[0], order == orders[1]))  # animals: no carcass button
            for entry in entries:
                action = order.action_fp_create_livestock() if order == orders[0] else order.action_fp_create_carcass()
                self.assertEqual(action['context']['default_gate_entry_id'], entry.id)
                self.env[action['res_model']].with_context(action['context']).create({})
                order.invalidate_recordset()
            self.assertFalse(order.fp_can_create_livestock or order.fp_can_create_carcass)
        self.assertFalse(orders[0]._fp_must_ask_carcass())
        arch = self.env['gate.entry'].get_view(view_type='form')['arch']
        self.assertNotIn('Create Carcass', arch)
        self.assertNotIn('Create Animal Intake', arch)

    def test_66_a_carcass_is_not_created_without_a_quality_check(self):
        self.env['fp.quality.test.template'].search([('check_type', '=', 'carcass')]).active = False
        for create in (self._new_carcass, lambda: Form(self.env['carcass.intake'])):  # also on New
            with self.assertRaisesRegex((UserError, RedirectWarning), 'Configure the carcass inspection first'):
                create()

    def test_67_an_animal_intake_needs_its_order_and_a_health_check_template(self):
        plain = self._order_of(self.env['product.product'].create({'name': 'Salt 67'}))
        for order, message in ((plain.browse(), 'Choose the purchase order'), (plain, 'no live animal product')):
            intake = self._intake(('pending',))
            intake.purchase_id = order
            with self.assertRaisesRegex(UserError, message):
                intake.action_start_lairage()
            self.assertEqual(intake.state, 'draft')
        intake.purchase_id = self.order
        self.env['fp.quality.test.template'].search([('check_type', '=', 'livestock')]).active = False
        intake.qc_template_id = False
        self.company.fp_gate_entry_enabled = False
        order = self._order_of(self.order.order_line.product_id)
        for method in (intake.action_start_lairage, order.action_fp_create_livestock, self._intake,
                       lambda: Form(self.env['livestock.intake'])):
            with self.assertRaisesRegex((UserError, RedirectWarning), 'Configure the live animal health check first'):
                method()

    def test_68_without_gate_entry_the_animals_are_weighed_on_the_intake(self):
        self.company.fp_gate_entry_enabled = False
        intake = self._intake(('pending', 'pending'))
        intake.line_ids[1].live_weight = 0.0
        with self.assertRaisesRegex(UserError, 'TAG2'):  # every animal is weighed
            intake.action_start_lairage()
        with self.assertRaises(ValidationError):
            intake.write({'gross_weight': 900.0, 'tare_weight': 1000.0})
        intake.write({'gross_weight': 1900.0, 'tare_weight': 0.0})
        self.assertFalse(intake.weighbridge_weight)
        with self.assertRaisesRegex(UserError, 'both the loaded and the empty'):
            intake.action_start_lairage()
        intake.tare_weight = 1000.0
        self.assertEqual(intake.weighbridge_weight, 900.0)
        intake.line_ids[1].live_weight = 400.0  # 800 on the lines, 900 on the vehicle
        with self.assertRaisesRegex(UserError, 'net weight of the vehicle'):
            intake.action_start_lairage()
        intake.action_apply_weighbridge_weight()
        self.assertEqual(intake.line_ids.mapped('live_weight'), [450.0, 450.0])
        intake.action_start_lairage()
        for check in intake.qc_check_ids:
            self._pass_tests(check)
            check.action_validate()
        self.assertEqual((intake.state, intake.total_live_weight), ('inspected', 900.0))
        # weights changed in lairage hold the animals back; put right, they move on without another check
        for correct in (lambda i: i.write({'tare_weight': 1200.0}), lambda i: i.action_apply_weighbridge_weight()):
            intake = self._intake(('pending', 'pending'))
            intake.action_start_lairage()
            intake.write({'gross_weight': 2000.0, 'tare_weight': 1000.0})
            for check in intake.qc_check_ids:
                self._pass_tests(check)
                check.action_validate()
            self.assertEqual(intake.state, 'lairage')
            correct(intake)
            self.assertEqual(intake.state, 'inspected')
        # weighed one by one, without a vehicle
        intake = self._intake(('pending',))
        intake.line_ids.tag_number = 'TAG68'
        intake.action_start_lairage()
        self.assertEqual(intake.state, 'lairage')

    def test_69_with_a_gate_entry_the_weighbridge_ticket_is_used(self):
        intake = self._weighed_intake(1000.0)
        intake.write({'gross_weight': 5000.0, 'tare_weight': 1000.0})  # not looked at
        self.assertEqual(intake.weighbridge_weight, 1000.0)
        intake.action_start_lairage()  # the line weights may still be missing, as before
        self.assertEqual(intake.state, 'lairage')

    def test_70_two_carcasses_and_a_trimmed_one_get_no_lot_by_themselves(self):
        self.company.fp_gate_entry_enabled = False
        with Form(self.env['product.template']) as form:
            form.name = 'Beef 70'
            form.fp_is_meat = True
        meat = form.record.product_variant_id
        self.assertEqual((meat.tracking, meat.is_storable), ('lot', True))
        order = self._order_of(meat)
        order.order_line.product_qty = 200.0
        carcasses = self.env['carcass.intake'].create([
            {'partner_id': self.vendor.id, 'purchase_id': order.id, 'carcass_number': f'C70-{n}', 'hot_weight': 100.0,
             'species': 'goat'} for n in (1, 2)])
        self.assertEqual(carcasses.product_id, meat)
        self._pass_tests(carcasses[0].qc_check_id)
        carcasses[0].qc_check_id.action_validate()
        with self.assertRaisesRegex(UserError, carcasses[1].qc_check_id.name):
            order.action_fp_receive()
        check = carcasses[1].qc_check_id
        check.line_ids.write({'result_select': 'fail'})
        action = check.action_validate()
        wizard = self.env[action['res_model']].browse(action['res_id'])
        wizard.write({'inspection_result': 'partial', 'rejection_reason_id': self._reason()})
        with self.assertRaises(UserError):
            wizard.action_confirm()
        wizard.rejected_weight = 10.0
        wizard.action_confirm()
        self.assertEqual(carcasses.mapped('state'), ['inspected', 'disposal'])
        with self.assertRaisesRegex(UserError, 'not Inspected yet'):
            order.action_fp_receive()
        self.env['carcass.disposal'].create({'carcass_id': carcasses[1].id, 'weight': 10.0})
        carcasses[1].action_confirm_disposal()
        self._close_issues(order)
        order.action_fp_receive()
        self.assertFalse(carcasses.lot_id or carcasses.hold_id or order.picking_ids.move_line_ids.lot_id)
        # several carcasses: a lot named like its carcass is recognised
        line = order.picking_ids.move_line_ids
        line.write({'lot_name': 'C70-2', 'quantity': 1.0})
        other = line.copy({'lot_name': 'C70-X', 'quantity': 1.0})
        self.assertEqual(other.move_id, line.move_id)
        order.picking_ids.move_ids.picked = True
        picking = order.picking_ids
        picking.with_context(skip_backorder=True).button_validate()
        self.assertEqual(picking.state, 'done')
        self.assertEqual(carcasses.mapped('lot_id.name'), ['C70-2'])
        self.assertFalse(carcasses[0].lot_id)

    def test_71_an_order_of_animals_waits_for_its_intake(self):
        self.company.fp_gate_entry_enabled = False
        order = self._order_of(self.order.order_line.product_id)
        with self.assertRaisesRegex(UserError, 'Animal intake not created for Live Cow'):
            order.action_fp_receive()
        intake = self._intake(('pending',))
        intake.purchase_id = order
        with self.assertRaisesRegex(UserError, intake.name):
            order.action_fp_receive()
        intake.action_start_lairage()
        with self.assertRaisesRegex(UserError, intake.name):
            order.action_fp_receive()
        self._pass_tests(intake.qc_check_ids)
        intake.qc_check_ids.action_validate()
        self.assertEqual(intake.state, 'inspected')
        for receive in (order.action_fp_receive, lambda: self._receive_by_inventory(order)):
            with self.assertRaisesRegex(UserError, 'has no carcass for TAG1'):
                receive()
        intake.action_create_carcasses()
        self.assertEqual(intake.state, 'done')
        with self.assertRaisesRegex(UserError, 'not Inspected yet: TAG1'):
            self._receive_by_inventory(order)
        intake.carcass_ids.action_cancel()  # the animal then needs another one
        self.assertEqual(intake.state, 'inspected')
        with self.assertRaisesRegex(UserError, 'has no carcass for TAG1'):
            order.action_fp_receive()
        self.env.invalidate_all()
        intake.action_create_carcasses()
        carcass = intake.carcass_ids.filtered(lambda c: c.state != 'cancel')
        carcass.hot_weight = 100.0
        self._pass_tests(carcass.qc_check_id)
        carcass.qc_check_id.action_validate()
        order.action_fp_receive()

    def test_72_no_template_is_delivered_and_one_made_from_a_specification_is_used(self):
        Template = self.env['fp.quality.test.template']
        Template.search([('check_type', 'in', ('livestock', 'carcass'))]).unlink()
        self.env.user.group_ids |= self.env.ref('fp_base.group_fp_qa_manager')
        with self.assertRaises(RedirectWarning) as error:  # the quality team is taken to the specifications
            self._new_carcass()
        self.assertEqual(error.exception.args[1]['context'], {'default_spec_type': 'carcass'})
        spec = self.env['fp.quality.spec'].create({
            'title': 'Carcass', 'spec_type': 'carcass', 'line_ids': [Command.create({
                'parameter_id': self.env.ref('fp_procurement.qc_param_carcass_chill').id, 'name': 'Chilled',
                'test_type': 'pass_fail'})]})
        spec.action_approve()
        template = Template.browse(spec.action_create_template()['res_id'])
        carcass = self._new_carcass()
        self.assertEqual(carcass.qc_check_id.template_id, template)
        self.assertEqual(carcass.qc_check_id.line_ids.mapped('name'), ['Chilled'])

    def test_73_the_lot_shows_the_inspection_of_its_carcass(self):
        carcass = self._new_carcass()
        check = carcass.qc_check_id
        self._pass_tests(check)
        check.action_validate()
        lot = carcass.lot_id
        self.assertEqual((check.lot_id, lot.fp_check_count), (lot, 1))
        self.assertEqual(self.env['fp.quality.check'].search(lot.action_view_fp_checks()['domain']), check)
        self.assertEqual(lot.fp_qa_state, 'quarantine')  # the release stays a decision of QA
        self.assertFalse(lot._fp_release_checks())
        self.env.user.group_ids |= self.env.ref('fp_base.group_fp_quality_control')
        arch = etree.fromstring(lot.get_view(view_type='form')['arch'])
        button = arch.find(".//button[@name='action_view_fp_coas']")
        self.assertEqual(button.get('invisible'), 'fp_carcass_id and fp_coa_count == 0')

    def test_74_a_received_cooking_only_carcass_keeps_its_restriction(self):
        self.company.fp_gate_entry_enabled = False
        meat = self.env['product.product'].create(
            {'name': 'Beef 74', 'fp_is_meat': True, 'is_storable': True, 'tracking': 'lot'})
        order = self._order_of(meat)
        carcass = self._new_carcass(purchase_id=order.id, inspection_result='cook_only',
                                    rejection_reason_id=self._reason())
        self._inspect(carcass)
        self.assertEqual((carcass.state, bool(carcass.lot_id)), ('inspected', False))
        self._close_issues(order)
        order.action_fp_receive()
        picking = order.picking_ids
        picking.move_line_ids.lot_name = 'COOK-74'
        picking.move_ids.picked = True
        picking.button_validate()
        self.assertEqual((carcass.lot_id.name, carcass.lot_id.fp_use_restriction), ('COOK-74', 'Cook only'))

    def test_75_the_template_of_the_product_is_used_before_the_general_one(self):
        self.company.fp_gate_entry_enabled = False
        products = self.env['product.product'].create([
            {'name': 'Cow 75', 'fp_is_animal': True}, {'name': 'Goat 75', 'fp_is_animal': True},
            {'name': 'Beef 75', 'fp_is_meat': True}, {'name': 'Mutton 75', 'fp_is_meat': True}])
        cow, goat, beef, mutton = products
        own = {}
        for product, check_type, parameter in ((cow, 'livestock', 'livestock_gait'), (beef, 'carcass', 'carcass_chill')):
            spec = self.env['fp.quality.spec'].create({
                'title': product.name, 'spec_type': check_type, 'product_id': product.id, 'state': 'approved',
                'line_ids': [Command.create({
                    'parameter_id': self.env.ref(f'fp_procurement.qc_param_{parameter}').id, 'name': 'P', 'test_type': 'pass_fail'})]})
            own[product] = self.env['fp.quality.test.template'].browse(spec.action_create_template()['res_id'])
            self.assertEqual(own[product].product_id, product)
        for product, template in ((cow, own[cow]), (goat, self.templates['livestock'])):
            order = self._order_of(product)
            with Form(self.env['livestock.intake'].with_context(order.action_fp_create_livestock()['context'])) as form:
                self.assertEqual(form.qc_template_id, template)
            with Form(self.env['livestock.intake']) as form:
                form.partner_id = self.vendor
                form.purchase_id = order
                self.assertEqual(form.qc_template_id, template)
            self.assertEqual(self.env['livestock.intake'].create(
                {'partner_id': self.vendor.id, 'purchase_id': order.id}).qc_template_id, template)
        for product, template in ((beef, own[beef]), (mutton, self.templates['carcass'])):
            order = self._order_of(product)
            self.assertEqual(self._new_carcass(purchase_id=order.id).qc_check_id.template_id, template)
        self.templates['carcass'].active = False  # only the one of beef is left
        with self.assertRaisesRegex((UserError, RedirectWarning), 'Mutton 75'):
            order.action_fp_create_carcass() if order.fp_can_create_carcass else self._new_carcass(purchase_id=order.id)
        for model in ('fp.quality.spec', 'fp.quality.test.template'):
            field = etree.fromstring(self.env[model].get_view(view_type='form')['arch']).find(".//sheet//field[@name='product_id']")
            self.assertNotIn('carcass', field.get('invisible'))

    def test_76_an_order_of_animals_and_meat_goes_through_both_flows(self):
        """The same with and without gate entries: both buttons, and Receive waits for both inspections."""
        animal, meat = self.env['product.product'].create([
            {'name': 'Cow 76', 'fp_is_animal': True}, {'name': 'Beef 76', 'fp_is_meat': True}])
        for gate in (False, True):
            self.company.fp_gate_entry_enabled = gate
            order = self._order_of(animal, meat)
            entry = self.env['gate.entry']
            if gate:
                with self.assertRaisesRegex(UserError, 'Gate entry not created'):
                    order.action_fp_receive()
                entry = entry.create({
                    'vehicle_number': 'TN76AA0001', 'driver_name': 'D', 'partner_id': self.vendor.id,
                    'purchase_id': order.id, 'inspection_skipped': True, 'state': 'entered'})
                order.invalidate_recordset()
                with self.assertRaisesRegex(UserError, 'Weigh the vehicle'):
                    order.action_fp_receive()
                self._ticket(entry)
                entry.state = 'weighing'
                order.invalidate_recordset()
            self.assertTrue(order.fp_can_create_livestock and order.fp_can_create_carcass)
            with self.assertRaisesRegex(UserError, 'Animal intake not created for Cow 76'):
                order.action_fp_receive()

            # the animals, up to their own carcass records
            action = order.action_fp_create_livestock()
            intake = self.env['livestock.intake'].with_context(action['context']).create({
                'line_ids': [Command.create({'tag_number': 'T76', 'live_weight': 300.0})]})
            self.assertEqual((intake.purchase_id, intake.gate_entry_id), (order, entry))
            with self.assertRaisesRegex(UserError, intake.name):
                order.action_fp_receive()
            intake.action_start_lairage()
            self._pass_tests(intake.qc_check_ids)
            intake.qc_check_ids.action_validate()
            intake.action_create_carcasses()
            intake.carcass_ids.carcass_number = 'T76-%s' % gate
            self._finish_carcasses(intake)
            order.invalidate_recordset()

            # then the meat: its carcass is asked, although the animal already has one
            self.assertEqual((order.fp_can_create_livestock, order.fp_can_create_carcass), (False, True))
            action = self._receive_answer(order).action_create_carcass()
            carcass = self.env['carcass.intake'].with_context(action['context']).create({'hot_weight': 100.0})
            self.assertEqual((carcass.product_id, carcass.gate_entry_id), (meat, entry))
            order.invalidate_recordset()
            self.assertFalse(order.fp_can_create_carcass)
            with self.assertRaisesRegex(UserError, carcass.qc_check_id.name):
                order.action_fp_receive()
            self._pass_tests(carcass.qc_check_id)
            carcass.qc_check_id.action_validate()
            self.assertIsNone(self._receive_answer(order))

    def _spec_template(self, spec_type, product=None):
        """A template made from an approved specification, for one product or (none) for all of them."""
        spec = self.env['fp.quality.spec'].create({
            'title': product.name if product else 'All', 'spec_type': spec_type, 'state': 'approved',
            'product_id': product.id if product else False,
            'line_ids': [Command.create({'name': 'P', 'test_type': 'pass_fail'})]})
        return self.env['fp.quality.test.template'].browse(spec.action_create_template()['res_id'])

    def test_77_a_template_of_another_product_is_never_used(self):
        self.company.fp_gate_entry_enabled = False
        for template in self.templates.values():
            template.active = False
        cow, goat, beef, mutton = self.env['product.product'].create([
            {'name': 'Cow 77', 'fp_is_animal': True}, {'name': 'Goat 77', 'fp_is_animal': True},
            {'name': 'Beef 77', 'fp_is_meat': True}, {'name': 'Mutton 77', 'fp_is_meat': True}])
        cow_check, beef_check = self._spec_template('livestock', cow), self._spec_template('carcass', beef)
        errors = (UserError, RedirectWarning)
        # only product A is configured: product B is stopped everywhere
        goats, muttons = self._order_of(goat), self._order_of(mutton)
        with self.assertRaisesRegex(errors, 'Goat 77'):
            goats.action_fp_create_livestock()
        with self.assertRaisesRegex(errors, 'Mutton 77'):
            muttons.action_fp_create_carcass()
        intake = self.env['livestock.intake'].create({
            'partner_id': self.vendor.id, 'purchase_id': goats.id, 'qc_template_id': cow_check.id,
            'line_ids': [Command.create({'tag_number': 'G77', 'live_weight': 40.0})]})
        with self.assertRaisesRegex(errors, 'Goat 77'):
            intake.action_start_lairage()
        with Form(self.env['livestock.intake']) as form:  # no order yet: not the template of the cow
            self.assertFalse(form.qc_template_id)
            form.partner_id = self.vendor
            form.purchase_id = self._order_of(cow)
            self.assertEqual(form.qc_template_id, cow_check)

        # a template without product serves every animal and every meat that has none of its own
        all_animals, all_meat = self._spec_template('livestock'), self._spec_template('carcass')
        intake.action_start_lairage()
        self.assertEqual((intake.qc_check_ids.template_id, intake.qc_check_ids.product_id), (all_animals, goat))
        self.assertEqual(self._new_carcass(purchase_id=muttons.id).qc_check_id.template_id, all_meat)
        carcass = self._new_carcass(purchase_id=self._order_of(beef, mutton).id)
        check = carcass.qc_check_id
        self.assertEqual((check.product_id, check.template_id), (beef, beef_check))
        carcass.product_id = mutton  # the open check follows the product
        self.assertEqual((check.product_id, check.template_id, check.lines_template_id), (mutton, all_meat, all_meat))

        # the carcass of an animal is matched on the animal, not on the product it is stocked as
        stocked = self.env.ref('fp_procurement.product_carcass_goat')
        stocked.fp_is_meat = True
        self._spec_template('carcass', stocked)
        self._pass_tests(intake.qc_check_ids)
        intake.qc_check_ids.action_validate()
        intake.action_create_carcasses()
        self.assertEqual(intake.carcass_ids.product_id, stocked)
        self.assertEqual(intake.carcass_ids.qc_check_id.template_id, all_meat)
        self.assertEqual(intake.carcass_ids.qc_check_id.fp_template_product_ids, goat)

    def test_78_every_animal_of_the_order_has_its_own_health_check_template(self):
        self.company.fp_gate_entry_enabled = False
        cow, goat = self.env['product.product'].create([
            {'name': 'Cow 78', 'fp_is_animal': True}, {'name': 'Goat 78', 'fp_is_animal': True}])
        cow_check, all_animals = self._spec_template('livestock', cow), self.templates['livestock']
        order = self._order_of(cow, goat)
        with Form(self.env['livestock.intake'].with_context(order.action_fp_create_livestock()['context'])) as form:
            self.assertFalse(form.qc_template_id)
            for product in (cow, goat):
                with form.line_ids.new() as line:
                    line.tag_number = product.name
                    line.product_id = product
                    line.live_weight = 50.0
        intake = form.save()
        intake.line_ids[1].product_id = False
        with self.assertRaisesRegex(UserError, 'Choose the animal of line Goat 78'):
            intake.action_start_lairage()
        intake.line_ids[1].product_id = goat
        intake.action_start_lairage()
        self.assertEqual([c.template_id for c in intake.qc_check_ids.sorted('id')], [cow_check, all_animals])
        self.assertEqual(self._intake().line_ids.product_id, self.order.order_line.product_id)  # one animal: filled

    def test_79_receipt_checks_match_the_product_of_the_order(self):
        self.company.fp_gate_entry_enabled = False
        flour, sugar, meat, box = self.env['product.product'].create([
            {'name': 'Flour 79', 'fp_is_ingredient': True, 'is_storable': True},
            {'name': 'Sugar 79', 'fp_is_ingredient': True, 'is_storable': True},
            {'name': 'Beef 79', 'fp_is_meat': True, 'is_storable': True, 'tracking': 'lot'},
            {'name': 'Box 79', 'is_storable': True}])
        self.env['fp.quality.trigger'].search([]).active = False
        self.env['fp.quality.test.template'].search([('check_type', '=', 'receipt')]).active = False
        self.env['fp.quality.spec'].search([('spec_type', '=', 'receipt')]).state = 'obsolete'
        own = self._spec_template('receipt', flour)
        order = self._order_of(flour, sugar)
        trigger = self.env['fp.quality.trigger'].create({
            'name': 'R', 'picking_type_id': order.picking_type_id.id, 'only_qc_products': False,
            'template_id': own.id})

        def checks(*products):
            found = self._order_of(*products).picking_ids.fp_check_ids
            return {c.product_id: c.template_id for c in found}

        self.assertEqual(checks(flour, sugar), {flour: own})  # chosen on the trigger: its product only
        trigger.template_id = False
        self.assertEqual(checks(flour, sugar), {flour: own})
        general = self._spec_template('receipt')
        self.assertEqual(checks(flour, sugar, meat, box), {flour: own, sugar: general, meat: general})
        picking = self._order_of(meat).picking_ids
        self.assertTrue(picking.fp_check_ids)
        self.assertFalse(picking.move_line_ids.lot_id)  # the lot of meat is still entered by the user

    def test_80_the_inspection_result_comes_from_the_check(self):
        """It cannot be chosen on the form; the reason can, so that a carcass can still be retained."""
        carcass = self._carcass('RO-80')
        with Form(carcass) as form:
            with self.assertRaises(AssertionError):
                form.inspection_result = 'rejected'
            form.rejection_reason_id = self.env.ref('fp_procurement.reason_localized_lesion')
        carcass.action_retain()
        self.assertEqual(carcass.state, 'retained')
        self._pass_tests(carcass.qc_check_id)
        carcass.qc_check_id.action_validate()
        self.assertEqual((carcass.inspection_result, carcass.state), ('passed', 'inspected'))

    def test_81_transfer_options_are_for_receipt_templates_only(self):
        names = ('blocking', 'auto_create_lot', 'release_on_pass')
        meat = self.env['product.product'].create({'name': 'Beef 81', 'fp_is_meat': True})
        carcass, animal = self._spec_template('carcass', meat), self._spec_template('livestock')
        raw = self._spec_template('receipt', meat)
        for template, shown in ((carcass, False), (animal, False), (raw, True)):
            self.assertEqual([template[name] for name in names], [shown] * 3)
            with Form(template) as form:
                self.assertEqual([not form._get_modifier(name, 'invisible') for name in names], [shown] * 3)
        carcass.blocking = True
        self.assertFalse(carcass.blocking)
        raw.release_on_pass = False
        self.assertEqual([raw[name] for name in names], [True, True, False])
        raw.check_type = 'carcass'
        self.assertFalse(any(raw[name] for name in names))
        raw.check_type = 'receipt'
        self.assertTrue(all(raw[name] for name in names))

    def _ticket(self, entry):
        return self.env['weighbridge.ticket'].create({
            'gate_entry_id': entry.id, 'gross_weight': 1800.0, 'tare_weight': 1500.0, 'state': 'done',
            'weight_source': 'manual'})

    def _receive_by_inventory(self, order):
        """Validate the receipt without going through the Receive button."""
        picking = order.picking_ids
        for line in picking.move_line_ids.filtered(lambda l: l.product_id.tracking == 'lot'):
            line.lot_name = 'INV-%s' % line.id
        picking.move_ids.picked = True
        picking.button_validate()
        return picking.state

    def test_82_every_setting_shows_and_asks_only_its_own_flow(self):
        animal, meat, plain = self.env['product.product'].create([
            {'name': 'Cow 82', 'fp_is_animal': True, 'is_storable': True},
            {'name': 'Beef 82', 'fp_is_meat': True, 'is_storable': True, 'tracking': 'lot'},
            {'name': 'Salt 82', 'is_storable': True}])
        menus = {name: self.env.ref('fp_procurement.menu_' + name).id
                 for name in ('gate_entry', 'weighbridge_ticket', 'carcass_intake', 'livestock_intake')}
        number = 0
        for gate, carcass, livestock in (
                (False, False, False), (False, True, False), (False, True, True),
                (True, False, False), (True, True, False), (True, True, True)):
            with self.subTest(gate=gate, carcass=carcass, livestock=livestock):
                self.company.write({'fp_livestock_enabled': False, 'fp_carcass_enabled': False})
                self.company.write({'fp_gate_entry_enabled': gate, 'fp_carcass_enabled': carcass,
                                    'fp_livestock_enabled': livestock})
                # only the menus, types, parameters and templates of the features that are on
                shown = self.env['ir.ui.menu'].load_web_menus(False)
                self.assertEqual({n: i in shown for n, i in menus.items()}, {
                    'gate_entry': gate, 'weighbridge_ticket': gate, 'carcass_intake': carcass,
                    'livestock_intake': livestock})
                used = {'vehicle': gate, 'carcass': carcass, 'livestock': livestock}
                for model, field in (('fp.quality.spec', 'spec_type'), ('fp.quality.test.template', 'check_type')):
                    types = dict(self.env[model].fields_get([field])[field]['selection'])
                    self.assertEqual({t: t in types for t in used}, used)
                for flag, on in (('is_vehicle_inspection', gate), ('is_carcass_check', carcass),
                                 ('is_livestock_check', livestock)):
                    self.assertEqual(bool(self.env['fp.qc.parameter'].search_count([(flag, '=', True)])), on)
                for check_type in ('carcass', 'livestock'):
                    self.assertEqual(self.templates[check_type].active, used[check_type])

                for products in (plain, meat, animal, animal | meat):
                    order = self._order_of(*products)
                    if gate:  # the gate comes first, whatever is bought
                        self.assertFalse(order.fp_can_create_livestock or order.fp_can_create_carcass)
                        for receive in (order.action_fp_receive, lambda: self._receive_by_inventory(order)):
                            with self.assertRaisesRegex(UserError, 'Gate entry not created'):
                                receive()
                        number += 1
                        entry = self.env['gate.entry'].create({
                            'vehicle_number': 'TN82AA%04d' % number, 'driver_name': 'D', 'state': 'entered',
                            'partner_id': self.vendor.id, 'purchase_id': order.id})
                        with self.assertRaisesRegex(UserError, 'Vehicle inspection of'):
                            order.action_fp_receive()
                        entry.inspection_skipped = True
                        with self.assertRaisesRegex(UserError, 'Weighbridge ticket of'):
                            order.action_fp_receive()
                        self._ticket(entry)
                        entry.state = 'weighing'
                        order.invalidate_recordset()
                    needs = (livestock and animal in products, carcass and meat in products)
                    self.assertEqual((order.fp_can_create_livestock, order.fp_can_create_carcass), needs)
                    if any(needs):  # neither Receive nor the inventory lets it in
                        with self.assertRaises(UserError):
                            self._receive_by_inventory(order)
                    if needs[0]:
                        with self.assertRaisesRegex(UserError, 'Animal intake not created for Cow 82'):
                            order.action_fp_receive()
                        intake = self.env['livestock.intake'].with_context(
                            order.action_fp_create_livestock()['context']).create({
                                'line_ids': [Command.create({'tag_number': 'T82', 'live_weight': 300.0})]})
                        intake.action_start_lairage()
                        with self.assertRaisesRegex(UserError, intake.name):
                            self._receive_by_inventory(order)
                        self._pass_tests(intake.qc_check_ids)
                        intake.qc_check_ids.action_validate()
                        intake.action_create_carcasses()
                        intake.carcass_ids.write({'carcass_number': 'T82-%s' % order.id, 'hot_weight': 150.0})
                        self._pass_tests(intake.carcass_ids.qc_check_id)
                        intake.carcass_ids.qc_check_id.action_validate()
                        self.assertEqual(intake.state, 'done')
                    if needs[1]:
                        with self.assertRaisesRegex(UserError, 'Beef 82 has no carcass inspection'):
                            self._receive_by_inventory(order)
                        action = self._receive_answer(order).action_create_carcass()
                        bought = self.env['carcass.intake'].with_context(action['context']).create({'hot_weight': 9.0})
                        with self.assertRaisesRegex(UserError, bought.qc_check_id.name):
                            self._receive_by_inventory(order)
                        self._pass_tests(bought.qc_check_id)
                        bought.qc_check_id.action_validate()
                        self.assertEqual(bought.state, 'inspected')
                    self.assertIsNone(self._receive_answer(order))
                    self.assertEqual(self._receive_by_inventory(order), 'done')
        # the intakes are started on the order, never on the gate entry
        arch = self.env['gate.entry'].get_view(view_type='form')['arch']
        self.assertNotIn('Create Carcass', arch)
        self.assertNotIn('Create Animal Intake', arch)

    def test_83_every_meat_of_the_order_needs_its_own_carcass(self):
        beef, mutton = self.env['product.product'].create([
            {'name': name, 'fp_is_meat': True, 'is_storable': True, 'tracking': 'lot'} for name in ('Beef 83', 'Mutton 83')])
        for gate in (False, True):
            self.company.fp_gate_entry_enabled = gate
            order = self._order_of(beef, mutton)
            if gate:
                entry = self.env['gate.entry'].create({
                    'vehicle_number': 'TN83AA0001', 'driver_name': 'D', 'partner_id': self.vendor.id,
                    'purchase_id': order.id, 'inspection_skipped': True, 'state': 'entered'})
                self._ticket(entry)
                entry.state = 'weighing'
                order.invalidate_recordset()
            self.assertTrue(order.fp_can_create_carcass)
            wizard = self._receive_answer(order)  # asked once for all
            self.assertEqual(wizard.line_ids.product_id, beef | mutton)
            wizard.line_ids.hot_weight = 5.0
            wizard.action_confirm()
            self.assertEqual(order.fp_carcass_ids.gate_entry_id, entry if gate else self.env['gate.entry'])
            for meat, result in ((beef, 'passed'), (mutton, 'rejected')):
                carcass = order.fp_carcass_ids.filtered(lambda c: c.product_id == meat)
                carcass.write({'inspection_result': result,
                               'rejection_reason_id': self._reason() if result == 'rejected' else False})
                self.assertEqual(carcass.product_id, meat)
                self._inspect(carcass)
                if carcass.state == 'disposal':
                    self.env['carcass.disposal'].create({'carcass_id': carcass.id, 'weight': 5.0})
                    carcass.action_confirm_disposal()
                order.invalidate_recordset()
            self.assertFalse(order.fp_can_create_carcass)
            self._close_issues(order)
            self.assertIsNone(self._receive_answer(order))
            rejected = order.picking_ids.move_ids.filtered(lambda m: m.product_id == mutton)
            self.assertEqual(rejected.quantity, 0.0)  # by itself
            rejected.quantity = 1.0
            with self.assertRaisesRegex(UserError, 'Mutton 83 was rejected'):
                self._receive_by_inventory(order)
            rejected.quantity = 0.0
            self.assertEqual(self._receive_by_inventory(order.with_context(skip_backorder=True)), 'done')
            self.assertEqual((beef.qty_available > 0, mutton.qty_available), (True, 0.0))

    # ------------------------------------------------------------------
    # The whole flow, done by the people who do it
    # ------------------------------------------------------------------
    def _entry(self, order, number, **vals):
        return self.env['gate.entry'].create(dict({
            'vehicle_number': number, 'driver_name': 'D', 'partner_id': self.vendor.id, 'purchase_id': order.id,
            'picking_id': order.picking_ids[:1].id, 'inspection_skipped': True, 'state': 'entered'}, **vals))

    def test_84_gate_rules_stop_every_user_and_only_for_vehicles_that_came(self):
        self.company.fp_gate_entry_enabled = True
        salt = self.env['product.product'].create({'name': 'Salt 84', 'is_storable': True})
        store = self._user('store84', 'stock.group_stock_user', 'fp_base.group_fp_user')
        operator = self._user('weigh84', 'fp_procurement.group_weighbridge_operator')
        order = self._order_of(salt)
        failed = self._entry(order, 'TN84AA0001')
        check = self.env['fp.quality.check'].create({
            'check_type': 'vehicle', 'gate_entry_id': failed.id, 'template_id': self.env['fp.quality.test.template'].search(
                [('check_type', '=', 'vehicle')], limit=1).id})
        failed.action_cancel()
        self.assertEqual(check.state, 'cancel')  # nothing is left open for it
        first, second = self._entry(order, 'TN84AA0002'), self._entry(order, 'TN84AA0003')
        for entry in (first, second):
            for receive in (order.action_fp_receive, lambda: self._receive_by_inventory(order.with_user(store))):
                with self.assertRaisesRegex(UserError, 'Weighbridge ticket of .*%s|%s' % (entry.name, entry.name)):
                    receive()
            ticket = self.env['weighbridge.ticket'].with_user(operator).create({
                'gate_entry_id': entry.id, 'gross_weight': 1800.0, 'tare_weight': 1500.0})
            ticket.action_record_weight()
            ticket.action_validate()  # the operator finishes the job
            self.assertEqual((ticket.state, entry.latest_net_weight), ('done', 300.0))
        second.on_hold = True
        with self.assertRaisesRegex(UserError, 'hold'):
            self._receive_by_inventory(order.with_user(store))
        second.on_hold = False
        self.assertEqual(self._receive_by_inventory(order.with_user(store)), 'done')

    def test_85_the_receipt_takes_in_the_accepted_weight(self):
        self.company.fp_gate_entry_enabled = False
        with Form(self.env['product.template']) as form:
            form.name = 'Beef 85'
            form.fp_is_meat = True
        meat = form.record.product_variant_id
        self.assertEqual((meat.uom_id, meat.fp_species), (self.env.ref('uom.product_uom_kgm'), 'cattle'))
        order = self._order_of(meat)
        order.order_line.product_qty = 6.0
        carcass = self._new_carcass(purchase_id=order.id, hot_weight=6.0, inspection_result='partial',
                                    rejected_weight=2.0, rejection_reason_id=self._reason())
        self._inspect(carcass)
        self.env['carcass.disposal'].create({'carcass_id': carcass.id, 'weight': 2.0})
        carcass.action_confirm_disposal()
        move = order.picking_ids.move_ids
        self.assertEqual((carcass.state, move.quantity), ('inspected', 4.0))
        move.quantity = 6.0
        with self.assertRaisesRegex(UserError, 'Only 4.0 kg of Beef 85 was accepted'):
            self._receive_by_inventory(order)
        move.quantity = 4.0
        with self.assertRaisesRegex(UserError, 'open quality issues'):
            self._receive_by_inventory(order)
        self._close_issues(order)
        self.assertEqual(self._receive_by_inventory(order.with_context(skip_backorder=True)), 'done')
        self.assertEqual((meat.qty_available, meat.fp_unreleased_qty), (0.0, 4.0))  # New Lot Status: Quarantine
        move.move_line_ids.lot_id.action_fp_release('ok')
        meat.invalidate_recordset()
        self.assertEqual((meat.qty_available, meat.fp_unreleased_qty), (4.0, 0.0))

    def test_86_a_truck_with_animals_and_meat(self):
        self.company.fp_gate_entry_enabled = True
        cow, goat, meat = self.env['product.product'].create([
            {'name': 'Cow 86', 'fp_is_animal': True}, {'name': 'Goat 86', 'fp_is_animal': True},
            {'name': 'Beef 86', 'fp_is_meat': True}])
        self.assertEqual((cow | goat).mapped('fp_species'), ['cattle', 'goat'])
        order = self._order_of(cow, goat, meat)
        entry = self._entry(order, 'TN86AA0001', state='weighing')
        self._ticket(entry)  # 300 kg with the meat
        order.invalidate_recordset()
        with Form(self.env['livestock.intake'].with_context(order.action_fp_create_livestock()['context'])) as form:
            for product, weight in ((cow, 200.0), (goat, 150.0)):
                with form.line_ids.new() as line:
                    line.tag_number = product.name
                    line.product_id = product
                    line.live_weight = weight
        intake = form.save()
        self.assertTrue(intake.fp_shared_truck)
        self.assertEqual(intake.line_ids.mapped('species'), ['cattle', 'goat'])
        with self.assertRaisesRegex(UserError, 'more than the whole load'):
            intake.action_start_lairage()
        intake.line_ids[1].live_weight = 0.0
        with self.assertRaisesRegex(UserError, 'Goat 86'):
            intake.action_start_lairage()
        intake.line_ids[1].live_weight = 30.0
        intake.action_start_lairage()
        self._pass_tests(intake.qc_check_ids)
        intake.qc_check_ids.action_validate()
        self.assertEqual((intake.state, intake.total_live_weight), ('inspected', 230.0))
        intake.action_create_carcasses()
        self.assertEqual(intake.carcass_ids.sorted('id').mapped('product_id'), self.env.ref(
            'fp_procurement.product_carcass_cattle') | self.env.ref('fp_procurement.product_carcass_goat'))
        only_goat = self._order_of(goat)
        self.assertEqual(self.env['livestock.intake'].create({
            'partner_id': self.vendor.id, 'purchase_id': only_goat.id}).species, 'goat')

    def test_87_the_order_opens_for_the_people_who_start_from_it(self):
        def buttons(user):
            arch = etree.fromstring(self.env['purchase.order'].with_user(user).get_view(view_type='form')['arch'])
            return {b.get('name') for b in arch.xpath('//header/button | //header/widget')}

        own = {'action_create_gate_entry', 'action_fp_create_livestock', 'action_fp_create_carcass'}
        guard = self._user('guard87', 'fp_procurement.group_gate_guard')
        inspector = self._user('vet87', 'fp_procurement.group_carcass_inspector')
        buyer = self._user('buyer87', 'purchase.group_purchase_user', 'stock.group_stock_user')
        self.assertEqual(buttons(guard), own)
        self.assertEqual(buttons(inspector), own - {'action_create_gate_entry'})
        self.assertFalse(buttons(buyer) & own)
        self.assertIn('action_fp_receive', buttons(buyer))
        self.company.fp_gate_entry_enabled = False
        order = self._order_of(self.order.order_line.product_id)
        for user in (guard, inspector):
            self.env.invalidate_all()
            arch = etree.fromstring(self.env['purchase.order'].with_user(user).get_view(view_type='form')['arch'])
            shown = {f.get('name') for f in arch.iter('field') if not any(True for _ in f.iterancestors('field'))}
            for name in sorted(shown):  # the form opens, in whatever order its fields are read
                self.env.invalidate_all()
                self.assertTrue(order.with_user(user).web_read({name: {}}), name)
            action = order.with_user(user).action_fp_create_livestock()
            self.assertTrue(Form(self.env['livestock.intake'].with_user(user).with_context(action['context'])))
            with self.assertRaises(AccessError):
                order.with_user(user).write({'partner_ref': 'x'})

    def test_88_a_receipt_template_is_enough_and_qa_can_validate_its_check(self):
        self.company.fp_gate_entry_enabled = False
        self.env['fp.quality.trigger'].search([]).unlink()
        flour, sugar = self.env['product.product'].create([
            {'name': name, 'fp_is_ingredient': True, 'is_storable': True, 'tracking': 'lot'} for name in ('Flour 88', 'Sugar 88')])
        template = self._spec_template('receipt', flour)
        qa = self._user('qa88', 'fp_base.group_fp_qa_manager')
        order = self._order_of(flour, sugar)
        check = order.picking_ids.fp_check_ids
        self.assertEqual((check.product_id, check.template_id), (flour, template))
        self._pass_tests(check.with_user(qa))
        check.with_user(qa).action_validate()
        self.assertEqual(check.state, 'pass')
        trigger = self.env['fp.quality.trigger'].search([])
        trigger.active = False  # switched off by the company: it is not made again
        self.assertFalse(self._order_of(flour).picking_ids.fp_check_ids)

    def test_89_the_check_form_shows_only_what_the_check_uses(self):
        self.company.fp_gate_entry_enabled = False
        order = self._order_of(self.env['product.product'].create({'name': 'Beef 89', 'fp_is_meat': True}))
        intake = self._intake()
        intake.action_start_lairage()
        carcass = self._new_carcass(purchase_id=order.id)
        raw = self.env['fp.quality.check'].create({'check_type': 'receipt', 'product_id': order.order_line.product_id.id})
        names = ('lot_id', 'picking_id', 'origin')
        for check, shown in ((intake.qc_check_ids[:1], False), (carcass.qc_check_id, False), (raw, True)):
            with Form(check) as form:
                self.assertEqual([not form._get_modifier(name, 'invisible') for name in names], [shown] * 3)
                self.assertNotEqual(form._get_modifier('fp_purchase_id', 'invisible'), not shown)
        self.assertEqual((intake.qc_check_ids.fp_purchase_id, carcass.qc_check_id.fp_purchase_id), (self.order, order))

    # ------------------------------------------------------------------
    # Ordered weight, weighed weight, received weight
    # ------------------------------------------------------------------
    def _by_kg(self, name, **vals):
        return self.env['product.product'].create(dict(
            name=name, is_storable=True, uom_id=self.env.ref('uom.product_uom_kgm').id, **vals))

    def _confirm_weight(self, order, user):
        action = order.with_user(user).action_fp_receive()
        self.assertEqual(action['res_model'], 'purchase.weight.wizard')
        return self.env['purchase.weight.wizard'].with_user(user).browse(action['res_id'])

    def test_90_one_kg_ordered_and_fifty_weighed_is_asked_and_received(self):
        self.company.fp_gate_entry_enabled = True
        buyer = self._user('buyer90', 'purchase.group_purchase_user', 'stock.group_stock_user')
        store = self._user('store90', 'stock.group_stock_user')
        meat = self._by_kg('Beef 90', fp_is_meat=True, tracking='lot')
        order = self._order_of(meat)
        order.order_line.product_qty = 1.0
        entry = self._entry(order, 'TN90AA0001')
        ticket = self.env['weighbridge.ticket'].create({
            'gate_entry_id': entry.id, 'gross_weight': 250.0, 'tare_weight': 200.0})
        self.assertEqual(ticket.fp_ordered_weight, 1.0)
        ticket.action_record_weight()
        ticket.action_validate()
        order.invalidate_recordset()
        carcass = Form(self.env['carcass.intake'].with_context(order.action_fp_create_carcass()['context'])).save()
        self.assertEqual((carcass.hot_weight, carcass.fp_ordered_weight), (50.0, 1.0))
        self._pass_tests(carcass.qc_check_id)
        carcass.qc_check_id.action_validate()
        self.assertEqual(order.picking_ids.move_ids.quantity, 50.0)
        self.assertIn('ordered 1.0 kg, weighed 50.0 kg', order.fp_weight_question)
        with self.assertRaisesRegex(UserError, 'ordered 1.0 kg, weighed 50.0 kg'):
            self._receive_by_inventory(order)
        with self.assertRaisesRegex(UserError, 'Only a purchasing user'):
            self.env['purchase.weight.wizard'].with_user(store).create({'purchase_id': order.id}).action_confirm()
        wizard = self._confirm_weight(order, buyer)
        self.assertIn('+49.00', wizard.summary)
        self.assertEqual(wizard.action_confirm()['res_model'], 'stock.picking')
        self.assertFalse(order.fp_weight_question)
        self.assertEqual(self._receive_by_inventory(order), 'done')
        self.assertEqual((meat.qty_available, order.order_line.qty_received, order.order_line.qty_to_invoice), (50.0,) * 3)

    def test_91_every_product_gets_its_own_weight(self):
        self.company.fp_gate_entry_enabled = False
        cow, meat = self._by_kg('Cow 91', fp_is_animal=True), self._by_kg('Beef 91', fp_is_meat=True)
        order = self._order_of(cow, meat)  # 2 kg each
        context = order.action_fp_create_livestock()['context']
        with Form(self.env['livestock.intake'].with_context(context)) as form:
            self.assertFalse(len(form.line_ids))  # the animals are entered by hand, split as they came
            with form.line_ids.new() as line:
                self.assertEqual((line.product_id, line.fp_ordered_weight), (cow, 2.0))
                line.live_weight = 2.0
        intake = form.record
        self.assertEqual((intake.line_ids.product_id, intake.line_ids.live_weight, intake.line_ids.fp_ordered_weight),
                         (cow, 2.0, 2.0))
        intake.line_ids = [Command.create({'product_id': cow.id, 'live_weight': 10.0})]
        # the web client keeps the context of the action on the buttons
        intake.with_context(context).action_start_lairage()
        self._pass_tests(intake.qc_check_ids)
        intake.qc_check_ids.action_validate()
        carcass = Form(self.env['carcass.intake'].with_context(order.action_fp_create_carcass()['context'])).save()
        self.assertEqual(carcass.hot_weight, 2.0)
        self.assertEqual(carcass.fp_ordered_weight, 2.0)
        self._pass_tests(carcass.qc_check_id)
        carcass.qc_check_id.action_validate()
        with Form(carcass) as form:  # the weight was wrong: corrected until it is received
            form.hot_weight = 7.0
        self.assertEqual((carcass.state, order.picking_ids.move_ids.sorted('id').mapped('quantity')), ('inspected', [12.0, 7.0]))
        carcass.hot_weight = 2.0
        self.assertEqual(order.picking_ids.move_ids.sorted('id').mapped('quantity'), [12.0, 2.0])
        self.assertEqual(order._fp_weight_differences(), [('Cow 91', 2.0, 12.0)])
        self._finish_carcasses(intake)
        self._confirm_weight(order, self.env.user).action_confirm()
        intake.line_ids[0].live_weight = 5.0  # another weight is asked again
        self.assertTrue(order._fp_must_confirm_weight())
        self._confirm_weight(order, self.env.user).action_confirm()
        self.assertEqual(self._receive_by_inventory(order), 'done')
        self.assertEqual((cow.qty_available, meat.qty_available), (15.0, 2.0))

    def test_92_raw_material_by_weight_units_and_tolerance(self):
        self.company.fp_gate_entry_enabled = True
        flour, sugar = self._by_kg('Flour 92'), self._by_kg('Sugar 92')
        boxes = self.env['product.product'].create({'name': 'Boxes 92', 'is_storable': True})
        orders = [self._order_of(flour), self._order_of(flour, sugar), self._order_of(boxes), self._order_of(flour, boxes)]
        for number, order in enumerate(orders):
            order.order_line.product_qty = 149.0 if number == 1 else 100.0
            self._ticket(self._entry(order, 'TN92AA000%s' % number))  # 300 kg
            order.invalidate_recordset()
        self.assertEqual([order._fp_weight_differences() for order in orders], [
            [('Flour 92', 100.0, 300.0)], [], [], []])  # 298 against 300 is within 2%
        self._confirm_weight(orders[0], self.env.user).action_confirm()
        self.assertEqual(orders[0].picking_ids.move_ids.quantity, 300.0)
        orders[1].order_line[0].product_qty = 50.0
        self.assertEqual(orders[1]._fp_weight_differences(), [('Whole load on the weighbridge', 199.0, 300.0)])
        self.env['ir.config_parameter'].sudo().set_param('fp_procurement.livestock_weight_tolerance', 60.0)
        self.assertFalse(orders[1]._fp_weight_differences())

    def test_93_dead_and_condemned_animals_are_not_received(self):
        self.company.fp_gate_entry_enabled = False
        birds = self._by_kg('Broiler 93', fp_is_animal=True)
        order = self._order_of(birds)
        order.order_line.product_qty = 300.0
        intake = self.env['livestock.intake'].create({
            'partner_id': self.vendor.id, 'purchase_id': order.id, 'line_ids': [
                Command.create({'live_weight': 200.0, 'animal_count': 100, 'dead_count': 10}),
                Command.create({'live_weight': 100.0, 'animal_count': 50})]})
        intake.line_ids[0].health_check_result = 'fit'
        intake.line_ids[1].write({'health_check_result': 'dead'})
        intake.state = 'inspected'
        self.assertEqual(order._fp_accepted_quantity(birds), 180.0)
        self.assertFalse(order._fp_weight_differences())
        self.assertEqual(Form(self.env['res.config.settings']).fp_weight_tolerance, 2.0)

    def test_94_the_weighbridge_ticket_says_that_the_weight_is_not_the_ordered_one(self):
        self.company.fp_gate_entry_enabled = True
        flour, sugar = self._by_kg('Flour 94'), self._by_kg('Sugar 94')
        order = self._order_of(flour, sugar)
        order.order_line.product_qty = 1.0
        first, second = self._entry(order, 'TN94AA0001'), self._entry(order, 'TN94AA0002')
        with Form(self.env['weighbridge.ticket'].with_context(default_gate_entry_id=first.id)) as form:
            self.assertFalse(form.fp_weight_warning)
            form.gross_weight = 450.0
            self.assertFalse(form.fp_weight_warning)  # not before both weights are known
            form.tare_weight = 400.0
            self.assertIn('is 50.00 kg, but only 2.00 kg of goods was ordered: 48.00 kg too much', form.fp_weight_warning)
            form.gross_weight = 401.0
            self.assertFalse(form.fp_weight_warning)  # less is fine
        form.record.action_record_weight()
        form.record.action_validate()
        ticket = self.env['weighbridge.ticket'].create({
            'gate_entry_id': second.id, 'gross_weight': 402.0, 'tare_weight': 400.0})
        self.assertIn('other vehicles of the order brought 1.00 kg', ticket.fp_weight_warning)  # 3 kg together
        ticket.gross_weight = 401.0
        self.assertFalse(ticket.fp_weight_warning)
        boxes = self._order_of(self.env['product.product'].create({'name': 'Boxes 94'}))
        self.assertFalse(self._ticket(self._entry(boxes, 'TN94AA0003')).fp_weight_warning)

    def test_95_an_open_ncr_or_capa_of_a_vehicle_or_animal_stops_the_receipt(self):
        self.company.fp_gate_entry_enabled = False
        order = self._order_of(self.order.order_line.product_id)
        intake = self._intake(('fit', 'rejected'))
        intake.purchase_id = order
        intake.line_ids[1].write({'outcome': 'condemned', 'rejection_reason_id': self._reason()})
        intake.state = 'inspected'
        self._finish_carcasses(intake)
        with self.assertRaisesRegex(UserError, 'not disposed of yet'):
            order.action_fp_receive()
        self.env['livestock.disposal'].create({'intake_id': intake.id, 'line_id': intake.line_ids[1].id, 'weight': 400.0})
        intake.action_confirm_disposals()
        intake.fp_ncr_id = self.env['fp.ncr'].sudo().create({'description': 'Sick animal', 'source': 'test'})
        with self.assertRaisesRegex(UserError, intake.fp_ncr_id.name):
            order.action_fp_receive()
        intake.fp_ncr_id.sudo().state = 'closed'
        order.action_fp_receive()

        self.company.fp_gate_entry_enabled = True
        store = self._user('store95', 'stock.group_stock_user')
        order = self._order_of(self.env['product.product'].create({'name': 'Salt 95', 'is_storable': True}))
        refused, entry = self._entry(order, 'TN95AA0001'), self._entry(order, 'TN95AA0002')
        check = self.env['fp.quality.check'].create({
            'check_type': 'vehicle', 'gate_entry_id': refused.id,
            'template_id': self.env['fp.quality.test.template'].search([('check_type', '=', 'vehicle')], limit=1).id})
        check.ncr_id = self.env['fp.ncr'].sudo().create({'description': 'Dirty truck', 'source': 'test'})
        refused.state = 'refused'
        self._ticket(entry)
        order.invalidate_recordset()
        with self.assertRaisesRegex(UserError, check.ncr_id.name):
            self._receive_by_inventory(order.with_user(store))
        self._close_issues(order)
        self.assertEqual(self._receive_by_inventory(order.with_user(store)), 'done')

    def _weigh(self, entry, gross, tare):
        """Weigh a vehicle and give the warning that was shown."""
        ticket = self.env['weighbridge.ticket'].create({
            'gate_entry_id': entry.id, 'gross_weight': gross, 'tare_weight': tare})
        warning = ticket.fp_weight_warning
        ticket.action_record_weight()
        ticket.action_validate()
        entry.purchase_id.invalidate_recordset()
        return ticket, warning

    def test_96_the_weighbridge_counts_only_the_live_animals_of_a_mixed_order(self):
        self.company.fp_gate_entry_enabled = True
        cow, goat = self._by_kg('Cow 96', fp_is_animal=True), self._by_kg('Goat 96', fp_is_animal=True)
        meat = self._by_kg('Beef 96', fp_is_meat=True)
        order = self._order_of(cow, goat, meat)
        for line, quantity in zip(order.order_line, (2.0, 1.0, 1.0)):
            line.product_qty = quantity
        for number, (tare, warned) in enumerate(((197.0, False), (198.0, False), (199.0, False), (196.0, True))):
            other = self._order_of(cow, goat, meat)
            for line, quantity in zip(other.order_line, (2.0, 1.0, 1.0)):
                line.product_qty = quantity
            ticket, warning = self._weigh(self._entry(other, 'TN96AA000%s' % number), 200.0, tare)
            self.assertEqual((ticket.fp_ordered_weight, ticket.fp_ordered_animals, bool(warning)), (3.0, True, warned))
        self.assertIn('only 3.00 kg of live animals was ordered: 1.00 kg too much', warning)

        def intake_of(rows):
            with Form(self.env['livestock.intake'].with_context(order.action_fp_create_livestock()['context'])) as form:
                self.assertFalse(len(form.line_ids))
                for product, weight in rows:
                    with form.line_ids.new() as line:
                        line.product_id = product
                        line.live_weight = weight
            intake = form.record
            intake.action_start_lairage()
            self._pass_tests(intake.qc_check_ids)
            intake.qc_check_ids.action_validate()
            self._finish_carcasses(intake)
            order.invalidate_recordset()
            return intake

        # the animals come in two batches, then the meat
        first, second, third = (self._entry(order, 'TN96BB000%s' % n, state='weighing') for n in range(3))
        self.assertFalse(self._weigh(first, 200.0, 198.0)[1])
        self.assertTrue(order.fp_can_create_livestock)
        intake_of([(cow, 1.5), (cow, 0.5)])  # the goat did not come yet
        self.assertFalse(self._weigh(second, 200.0, 199.0)[1])
        intake_of([(goat, 1.0)])
        self.assertFalse(order.fp_can_create_livestock)  # all animals are there
        ticket, warning = self._weigh(third, 200.0, 199.0)
        self.assertEqual((ticket.fp_ordered_weight, ticket.fp_ordered_animals, warning), (1.0, False, False))
        carcass = Form(self.env['carcass.intake'].with_context(order.action_fp_create_carcass()['context'])).save()
        self.assertEqual(carcass.hot_weight, 1.0)
        self._pass_tests(carcass.qc_check_id)
        carcass.qc_check_id.action_validate()
        order.invalidate_recordset()
        self.assertFalse(order._fp_weight_differences())
        self.assertEqual(self._receive_by_inventory(order), 'done')
        self.assertEqual(order.order_line.mapped('qty_received'), [2.0, 1.0, 1.0])

    def test_97_the_rest_of_the_animals_and_meat_can_come_later_without_gate_entry(self):
        self.company.fp_gate_entry_enabled = False
        cow, meat = self._by_kg('Cow 97', fp_is_animal=True), self._by_kg('Beef 97', fp_is_meat=True)
        order = self._order_of(cow, meat)  # 2 kg each
        for batch in (1, 2):
            self.assertEqual((order.fp_can_create_livestock, order.fp_can_create_carcass), (True, True))
            with Form(self.env['livestock.intake'].with_context(order.action_fp_create_livestock()['context'])) as form:
                with form.line_ids.new() as line:
                    line.live_weight = 1.0
            intake = form.record
            order.invalidate_recordset()
            self.assertFalse(order.fp_can_create_livestock)  # one batch at a time
            intake.action_start_lairage()
            self._pass_tests(intake.qc_check_ids)
            intake.qc_check_ids.action_validate()
            self._finish_carcasses(intake)
            with Form(self.env['carcass.intake'].with_context(order.action_fp_create_carcass()['context'])) as form:
                self.assertEqual(form.hot_weight, 2.0 if batch == 1 else 1.0)
                form.hot_weight = 1.0
            self._pass_tests(form.record.qc_check_id)
            form.record.qc_check_id.action_validate()
            picking = order.picking_ids.filtered(lambda p: p.state != 'done')
            self.assertEqual(picking.move_ids.mapped('quantity'), [1.0, 1.0])
            picking.move_ids.picked = True
            wizard = picking.button_validate()
            if batch == 1:
                Form.from_action(self.env, wizard).save().process()
            self.assertEqual(picking.state, 'done')
            order.invalidate_recordset()
        self.assertEqual((order.fp_can_create_livestock, order.fp_can_create_carcass), (False, False))
        self.assertEqual(order.order_line.mapped('qty_received'), [2.0, 2.0])

    def test_98_complete_inspection_after_the_weight_finished_it_says_nothing(self):
        carcass = self._new_carcass(hot_weight=0.0)
        self._pass_tests(carcass.qc_check_id)
        carcass.qc_check_id.action_validate()
        self.assertEqual(carcass.state, 'draft')
        with self.assertRaisesRegex(UserError, 'Record the carcass weight'):
            carcass.action_complete_inspection()
        carcass.hot_weight = 3.0  # what the button of the form does first: save
        self.assertEqual(carcass.state, 'inspected')
        lot, inspected = carcass.lot_id, carcass.inspected_datetime
        carcass.action_complete_inspection()
        self.assertEqual((carcass.state, carcass.lot_id, carcass.inspected_datetime), ('inspected', lot, inspected))

    def test_99_a_rejected_carcass_does_not_stop_the_animals_of_the_order(self):
        self.company.fp_gate_entry_enabled = False
        cow, meat = self._by_kg('Cow 99', fp_is_animal=True), self._by_kg('Beef 99', fp_is_meat=True)
        order = self._order_of(cow, meat)
        intake = self.env['livestock.intake'].create({
            'partner_id': self.vendor.id, 'purchase_id': order.id, 'line_ids': [Command.create({'live_weight': 2.0})]})
        intake.action_start_lairage()
        self._pass_tests(intake.qc_check_ids)
        intake.qc_check_ids.action_validate()
        self._finish_carcasses(intake)
        carcass = self._new_carcass(purchase_id=order.id, product_id=meat.id, hot_weight=2.0,
                                    inspection_result='rejected', rejection_reason_id=self._reason())
        self._inspect(carcass)
        self.env['carcass.disposal'].create({'carcass_id': carcass.id, 'weight': 2.0})
        carcass.action_confirm_disposal()
        self._close_issues(order)
        self.assertEqual(order.action_fp_receive()['res_model'], 'stock.picking')
        self.assertEqual(self._receive_by_inventory(order.with_context(skip_backorder=True)), 'done')
        self.assertEqual(order.order_line.mapped('qty_received'), [2.0, 0.0])

    def test_100_the_receipt_shows_the_rejected_weight_and_asks_for_a_backorder(self):
        self.company.fp_gate_entry_enabled = False
        beef, mutton = self._by_kg('Beef 100', fp_is_meat=True), self._by_kg('Mutton 100', fp_is_meat=True)
        for answer in ('backorder', 'none'):
            order = self._order_of(beef, mutton)
            reason = self._reason()
            carcass = self._new_carcass(purchase_id=order.id, product_id=beef.id, hot_weight=2.0,
                                        inspection_result='rejected', rejection_reason_id=reason)
            self._inspect(carcass)
            self.env['carcass.disposal'].create({'carcass_id': carcass.id, 'weight': 2.0})
            carcass.action_confirm_disposal()
            self._inspect(self._new_carcass(purchase_id=order.id, product_id=mutton.id, hot_weight=2.0,
                                            inspection_result='passed'))
            self._close_issues(order)
            picking = order.picking_ids
            bad, good = (picking.move_ids.filtered(lambda m: m.product_id == p) for p in (beef, mutton))
            self.assertEqual((bad.quantity, bad.rejected_qty, bad.rejection_reason),
                             (0.0, 2.0, carcass.rejection_reason_id.name))
            self.assertEqual((good.quantity, good.rejected_qty, good.rejection_reason), (2.0, 0.0, False))
            order.action_fp_receive()
            self.assertEqual(bad.rejected_qty, 2.0)  # not added twice
            for line in good.move_line_ids.filtered(lambda l: l.product_id.tracking == 'lot' and not l.lot_id):
                line.lot_name = 'LOT-100-%s' % answer
            bad.picked, good.picked = True, False  # as the receipt form leaves them
            action = picking.button_validate()
            self.assertEqual(action['res_model'], 'stock.backorder.confirmation')
            wizard = Form(self.env[action['res_model']].with_context(action['context'])).save()
            wizard.process() if answer == 'backorder' else wizard.process_cancel_backorder()
            self.assertEqual((picking.state, good.state, good.quantity), ('done', 'done', 2.0))
            self.assertEqual(len(order.picking_ids), 2 if answer == 'backorder' else 1)
            self.assertEqual(bad.state == 'cancel', answer == 'none')
            self.assertFalse(picking.has_rejected_qty)  # it never came into stock: nothing to return

    def test_101_several_meats_are_ticked_in_one_list(self):
        self.company.fp_gate_entry_enabled = False
        beef, mutton, buff = [self._by_kg('%s 101' % n, fp_is_meat=True) for n in ('Beef', 'Mutton', 'Buff')]
        order = self._order_of(beef, mutton, buff)
        wizard = self._receive_answer(order)
        self.assertEqual([(l.product_id, l.quantity, l.hot_weight, l.create_carcass) for l in wizard.line_ids],
                         [(p, 2.0, 2.0, True) for p in (beef, mutton, buff)])
        self.assertTrue(all(wizard.line_ids.mapped('template_name')))
        with Form(wizard) as form:
            with form.line_ids.edit(2) as line:
                line.create_carcass = False
        action = wizard.action_confirm()
        carcasses = self.env['carcass.intake'].search(action['domain'])
        self.assertEqual((carcasses.product_id, carcasses.purchase_id), (beef | mutton, order))
        self.assertEqual(carcasses.mapped('hot_weight'), [2.0, 2.0])
        self.assertEqual(order.fp_no_carcass_product_ids, buff)
        with self.assertRaisesRegex(UserError, 'Inspection check'):  # not asked again: the checks come next
            order.action_fp_receive()
        for carcass in carcasses:
            self._pass_tests(carcass.qc_check_id)
            carcass.qc_check_id.action_validate()
        self.assertEqual(set(carcasses.mapped('state')), {'inspected'})
        self.assertIsNone(self._receive_answer(order))
        with self.assertRaisesRegex(UserError, 'in the meantime'):
            wizard.action_confirm()

        # nothing ticked: received at once
        order = self._order_of(beef, mutton)
        wizard = self._receive_answer(order)
        wizard.line_ids.create_carcass = False
        self.assertEqual(wizard.action_confirm()['res_model'], 'stock.picking')
        self.assertFalse(order.fp_carcass_ids)

        # Create Carcass on the order: the same list, and what is not ticked is not asked again either
        order = self._order_of(beef, mutton)
        action = order.action_fp_create_carcass()
        wizard = self.env[action['res_model']].browse(action['res_id'])
        wizard.line_ids[1].create_carcass = False
        self.assertEqual(wizard.action_confirm()['res_id'], order.fp_carcass_ids.id)
        order.invalidate_recordset()
        self.assertFalse(order.fp_can_create_carcass)
        self.assertEqual(order.fp_no_carcass_product_ids, mutton)
        order.fp_carcass_ids.state = 'cancel'
        order.invalidate_recordset()
        self.assertTrue(order.fp_can_create_carcass)  # cancelled: that one is asked again

    def test_102_the_list_says_which_meat_has_no_template(self):
        self.company.fp_gate_entry_enabled = False
        beef, mutton = self._by_kg('Beef 102', fp_is_meat=True), self._by_kg('Mutton 102', fp_is_meat=True)
        templates = self.env['fp.quality.test.template'].search([('check_type', '=', 'carcass')])
        template = self.env['fp.quality.test.template']._fp_intake_template('carcass')
        (templates - template).active = False
        template.product_id = beef
        order = self._order_of(beef, mutton)
        wizard = self._receive_answer(order)
        self.assertEqual(wizard.missing_template_names, mutton.display_name)
        with self.assertRaisesRegex((UserError, RedirectWarning), 'Mutton 102'):
            wizard.action_confirm()
        self.assertFalse(order.fp_carcass_ids)
        wizard.line_ids.filtered(lambda l: l.product_id == mutton).create_carcass = False
        self.assertFalse(wizard.missing_template_names)
        wizard.action_confirm()
        self.assertEqual(order.fp_carcass_ids.product_id, beef)

    def test_103_gate_entry_and_carcass_are_offered_once_and_again_for_a_backorder(self):
        beef = self._by_kg('Beef 103', fp_is_meat=True)
        order = self._order_of(beef)
        self.assertTrue(order.fp_can_create_gate_entry)

        def vehicle(number):
            action = order.action_create_gate_entry()
            wizard = self.env[action['res_model']].browse(action['res_id'])
            wizard.line_ids.write({'vehicle_number': number, 'driver_name': 'D'})
            entry = self.env['gate.entry'].browse(wizard.action_confirm()['res_id'])
            order.invalidate_recordset()
            self.assertFalse(order.fp_can_create_gate_entry)
            return entry

        vehicle('TN03AA0001').state = 'refused'
        order.invalidate_recordset()
        self.assertTrue(order.fp_can_create_gate_entry)  # the vehicle was sent away

        for number, weight in (('TN03AA0002', 1.5), ('TN03AA0003', 0.5)):
            entry = vehicle(number)
            with self.assertRaisesRegex(UserError, 'already entered'):
                order.action_create_gate_entry()
            entry.write({'inspection_skipped': True, 'state': 'entered'})
            self._weigh(entry, 200.0, 200.0 - weight)
            order.invalidate_recordset()
            self.assertTrue(order.fp_can_create_carcass)
            carcass = Form(self.env['carcass.intake'].with_context(order.action_fp_create_carcass()['context'])).save()
            self.assertEqual((carcass.gate_entry_id, carcass.hot_weight), (entry, weight))
            self._pass_tests(carcass.qc_check_id)
            carcass.qc_check_id.action_validate()
            order.invalidate_recordset()
            self.assertFalse(order.fp_can_create_carcass)  # less weight than ordered does not bring it back
            picking = order.picking_ids.filtered(lambda p: p.state != 'done')
            answer = picking.button_validate()
            if weight == 1.5:
                Form.from_action(self.env, answer).save().process()
            self.assertEqual(picking.state, 'done')
            order.invalidate_recordset()
            self.assertEqual(order.fp_can_create_gate_entry, weight == 1.5)  # for the rest
        self.assertFalse(order.fp_can_create_carcass)

    def test_104_the_new_lot_status_of_the_product_decides_for_meat_and_animals(self):
        self.company.fp_gate_entry_enabled = False
        for option in ('fp_is_animal', 'fp_is_meat'):
            product = Form(self.env['product.template'])
            product[option] = True
            self.assertTrue(product.fp_is_food)  # so the status is shown and used
        for status in ('released', 'quarantine'):
            meat = self._by_kg('Beef 104 ' + status, fp_is_meat=True, tracking='lot', fp_is_food=True,
                               fp_default_lot_status=status)
            order = self._order_of(meat)
            carcass = self._new_carcass(purchase_id=order.id, product_id=meat.id, hot_weight=2.0)
            self._pass_tests(carcass.qc_check_id)
            carcass.qc_check_id.action_validate()
            picking = order.picking_ids
            picking.move_line_ids.lot_name = 'LOT-104-' + status
            self.assertEqual(self._receive_by_inventory(order), 'done')
            self.assertEqual(picking.move_line_ids.lot_id.fp_status, status)
            self.assertEqual(meat.qty_available, 2.0 if status == 'released' else 0.0)

            # the carcass of a live animal, weighed before and after its check
            for weight_first in (True, False):
                own = self._new_carcass(product_id=meat.id, hot_weight=3.0 if weight_first else 0.0)
                self._pass_tests(own.qc_check_id)
                own.qc_check_id.action_validate()
                own.hot_weight = 3.0
                self.assertEqual((own.state, own.lot_id.fp_status), ('inspected', status))
            meat.invalidate_recordset()
            self.assertEqual(meat.qty_available, 8.0 if status == 'released' else 0.0)

    def _slaughter(self, order, rows, entry=False):
        """Take in animals [(product, live weight, carcass weight or None when dead)] and finish their carcasses."""
        order.invalidate_recordset()
        with Form(self.env['livestock.intake'].with_context(order.action_fp_create_livestock()['context'])) as form:
            for product, live, _carcass in rows:
                with form.line_ids.new() as line:
                    line.product_id = product
                    line.live_weight = live
        intake = form.record
        intake.action_start_lairage()
        for (_product, _live, weight), line in zip(rows, intake.line_ids):
            check = intake.qc_check_ids.filtered(lambda c, l=line: c.livestock_line_id == l)
            if weight is None:
                check.line_ids.write({'result_select': 'fail'})
                check.write({'health_result': 'dead'})
                self.env['fp.quality.check'].browse(check.id).with_context(fp_ask_closure=False).action_validate()
            else:
                self._pass_tests(check)
                check.action_validate()
        self.assertEqual(intake.state in ('inspected', 'done'), True)
        intake.action_create_carcasses()
        for (_product, _live, weight), line in zip(rows, intake.line_ids):
            if weight is not None:
                line.carcass_id.hot_weight = weight
                self._pass_tests(line.carcass_id.qc_check_id)
                line.carcass_id.qc_check_id.action_validate()
        intake.action_confirm_disposals()
        if order._fp_quality_blockers():
            self._close_issues(order)
        order.invalidate_recordset()
        return intake

    def test_105_the_receipt_takes_in_what_is_left_of_the_animals(self):
        self.company.fp_gate_entry_enabled = False
        sheep = self._by_kg('Mutton 105', fp_is_animal=True, tracking='lot', fp_species='sheep')
        order = self._order_of(sheep)
        order.order_line.product_qty = 3.0
        self.env.ref('fp_procurement.product_carcass_sheep')  # another product: the carcass is stocked apart
        self._slaughter(order, [(sheep, 1.0, None), (sheep, 2.0, 1.0)])
        move = order.picking_ids.move_ids
        self.assertEqual((move.quantity, move.rejected_qty, move.rejection_reason), (1.0, 1.0, 'Dead on Arrival'))

    def test_106_an_animal_stocked_as_its_own_carcass_is_in_stock_once(self):
        self.company.fp_gate_entry_enabled = False
        sheep = self.env.ref('fp_procurement.product_carcass_sheep')
        sheep.write({'fp_is_animal': True, 'fp_default_lot_status': 'released'})
        order = self._order_of(sheep)
        order.order_line.product_qty = 3.0
        before = sheep.qty_available
        intake = self._slaughter(order, [(sheep, 1.0, None), (sheep, 2.0, 1.0)])
        self.assertEqual(sheep.qty_available, before)  # it comes with the receipt
        picking = order.picking_ids
        self.assertEqual(picking.move_ids.quantity, 1.0)
        order.action_fp_receive()
        picking.move_line_ids.lot_name = 'LOT-106'
        Form.from_action(self.env, picking.button_validate()).save().process()
        sheep.invalidate_recordset()
        self.assertEqual((picking.state, sheep.qty_available), ('done', before + 1.0))
        self.assertEqual(intake.carcass_ids.lot_id.name, 'LOT-106')
        # the rest is on a backorder: not received before it comes
        order.invalidate_recordset()
        backorder = order.picking_ids - picking
        self.assertTrue(order.fp_can_create_livestock)
        for receive in (order.action_fp_receive, backorder.button_validate):
            with self.assertRaisesRegex(UserError, 'has not arrived yet'):
                receive()
        self._slaughter(order, [(sheep, 2.0, 1.5)])
        self.assertFalse(order._fp_weight_differences())
        self.assertEqual((backorder.move_ids.quantity, backorder.move_ids.rejected_qty), (1.5, 0.0))

    def test_107_animals_that_did_not_come_are_not_received(self):
        self.company.fp_gate_entry_enabled = False
        cow, goat = self._by_kg('Cow 107', fp_is_animal=True), self._by_kg('Goat 107', fp_is_animal=True)
        order = self._order_of(cow, goat)
        self._slaughter(order, [(cow, 2.0, 2.0)])
        order.action_fp_receive()
        picking = order.picking_ids
        self.assertEqual(picking.move_ids.mapped('quantity'), [2.0, 0.0])
        picking.move_ids[1].quantity = 2.0
        with self.assertRaisesRegex(UserError, 'Only 0.0 kg of Goat 107'):
            picking.button_validate()
        picking.move_ids[1].quantity = 0.0
        self.assertEqual(picking.button_validate()['res_model'], 'stock.backorder.confirmation')

    def test_108_a_replacement_is_weighed_and_rejected_goods_stay_on_their_receipt(self):
        self.company.fp_gate_entry_enabled = True
        beef, mutton = self._by_kg('Beef 108', fp_is_meat=True), self._by_kg('Mutton 108', fp_is_meat=True)
        order = self._order_of(beef, mutton)
        first = order.picking_ids
        self._weigh(self._entry(order, 'TN08AA0001'), 104.0, 100.0)
        self._receive_answer(order).action_confirm()
        for carcass in order.fp_carcass_ids:
            if carcass.product_id == beef:
                carcass.write({'inspection_result': 'rejected', 'rejection_reason_id': self._reason()})
            else:
                carcass.inspection_result = 'passed'
            self._inspect(carcass)
            if carcass.state == 'disposal':
                self.env['carcass.disposal'].create({'carcass_id': carcass.id, 'weight': 2.0})
                carcass.action_confirm_disposal()
        self._close_issues(order)
        order.action_fp_receive()
        Form.from_action(self.env, first.button_validate()).save().process()
        order.invalidate_recordset()
        backorder = order.picking_ids - first
        lost = first.move_ids.filtered(lambda m: m.product_id == beef)
        self.assertEqual((first.state, lost.state, lost.rejected_qty), ('done', 'cancel', 2.0))
        self.assertEqual((backorder.move_ids.rejected_qty, order.order_line.mapped('qty_received')), (0.0, [0.0, 2.0]))
        with self.assertRaisesRegex(UserError, 'has not arrived yet'):
            backorder.button_validate()
        self.assertNotEqual(backorder.state, 'cancel')

        entry = self._entry(order, 'TN08AA0002', picking_id=backorder.id)
        self.assertIn('2.00 kg', self.env['weighbridge.ticket'].new(
            {'gate_entry_id': entry.id, 'gross_weight': 105.0, 'tare_weight': 100.0}).fp_weight_warning)
        self.assertFalse(self._weigh(entry, 102.0, 100.0)[1])
        carcass = Form(self.env['carcass.intake'].with_context(order.action_fp_create_carcass()['context'])).save()
        self._pass_tests(carcass.qc_check_id)
        carcass.qc_check_id.action_validate()
        order.invalidate_recordset()
        self.assertFalse(order._fp_weight_differences())
        self.assertEqual((backorder.move_ids.quantity, backorder.move_ids.rejected_qty), (2.0, 0.0))
        backorder.button_validate()
        self.assertEqual((backorder.state, order.order_line.mapped('qty_received')), ('done', [2.0, 2.0]))
