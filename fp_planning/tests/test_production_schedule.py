# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

from odoo import Command, fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import Form, freeze_time, tagged
from odoo.tools.safe_eval import safe_eval

from odoo.addons.fp_production.tests.common import FpProductionCommon

WEEK = timedelta(days=7)


@tagged('post_install', '-at_install')
@freeze_time('2027-02-01 00:00:00')  # a Monday
class TestProductionSchedule(FpProductionCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        env.company.partner_id.tz = env.user.tz = 'UTC'
        (cls.line1 | cls.line2).resource_id.tz = 'UTC'
        # shelf-life studies have their own tests: a recipe can be released without one here
        env.ref('base.group_user').sudo().implied_ids -= env.ref('fp_recipe.group_fp_recipe_shelf_life')
        cls.week1 = fields.Date.to_date('2027-02-01')
        cls.week2, cls.week3 = cls.week1 + WEEK, cls.week1 + 2 * WEEK
        cls.oven = env['mrp.workcenter'].create({
            'name': 'Schedule Oven', 'resource_calendar_id': env['resource.calendar'].create({
                'name': '40 hours', 'attendance_ids': [Command.clear()] + [Command.create({
                    'name': f'Day {day}', 'dayofweek': str(day), 'hour_from': 8, 'hour_to': 16}) for day in range(5)]}).id})
        cls.biscuit, cls.cracker = env['product.product'].create([{
            'name': f'Schedule {name}', 'is_storable': True, 'tracking': 'lot', 'fp_is_food': True,
            'use_expiration_date': True, 'expiration_time': 90, 'uom_id': cls.kg_uom.id,
        } for name in ('Biscuit', 'Cracker')])
        # 100 in 8 hours: the oven makes 500 in a week
        cls.bom, cls.cracker_bom = env['mrp.bom'].create([{
            'product_tmpl_id': product.product_tmpl_id.id, 'product_qty': 100, 'product_uom_id': cls.kg_uom.id,
            'operation_ids': [Command.create({
                'name': 'Bake', 'workcenter_id': cls.oven.id, 'time_mode': 'manual', 'time_cycle_manual': 480})],
        } for product in (cls.biscuit, cls.cracker)])

    def _stock(self, quantity, status='released', days=60, product=None):
        product = product or self.biscuit
        lot = self.env['stock.lot'].create({
            'name': f'{product.name}-{status}-{days}', 'product_id': product.id,
            'expiration_date': fields.Datetime.now() + timedelta(days=days)})
        self.env['stock.quant']._update_available_quantity(product, self.plant.lot_stock_id, quantity, lot_id=lot)
        lot.sudo().fp_qa_state = 'released' if status == 'on_hold' else status
        if status == 'on_hold':
            reason = self.env['fp.hold.reason'].search([], limit=1)
            self.env['fp.hold'].create({'lot_id': lot.id, 'reason_id': reason.id})
        self.assertEqual(lot.fp_status, status)
        return lot

    def _schedule(self, week, need, product=None, **vals):
        return self.env['fp.production.schedule'].create({'week_start': week, 'line_ids': [Command.create(
            {'product_id': (product or self.biscuit).id, 'need_qty': need, **vals})]})

    def _create_orders(self, schedule):
        """Create Orders, and Continue in the dialog that asks first. Returns that dialog."""
        action = schedule.action_create_orders()
        wizard = self.env['fp.schedule.confirm.wizard']
        if action.get('res_model') == wizard._name:
            self.assertFalse(schedule.production_ids, 'nothing is created before the answer')
            wizard = wizard.browse(action['res_id'])
            action = wizard.action_continue()
        self.assertEqual(action['params']['type'], 'success')
        return wizard

    def _numbers(self, schedule):
        schedule.line_ids.invalidate_recordset()
        line = schedule.line_ids
        return line.stock_qty, line.making_qty, line.to_make_qty, line.early_qty

    def test_need_becomes_orders_in_two_weeks(self):
        self._stock(300)
        schedule = self._schedule(self.week2, 1000)
        self.assertEqual(self._numbers(schedule), (300, 0, 700, 200))
        self.assertEqual((schedule.line_ids.workcenter_id, schedule.line_ids.status), (self.oven, 'early'))
        self.assertAlmostEqual(schedule.load, 1.4)

        wizard = self._create_orders(schedule)
        self.assertEqual((wizard.order_count, wizard.skipped, wizard.full), (2, '', ''))
        self.assertEqual(wizard.early, '200.00 kg of Schedule Biscuit in Week 5 (1 Feb - 7 Feb)')
        orders = schedule.production_ids.sorted('date_start')
        self.assertEqual(orders.mapped('product_qty'), [200, 500])
        self.assertEqual(orders.mapped('date_start'), [
            fields.Datetime.to_datetime('2027-02-01 08:00:00'), fields.Datetime.to_datetime('2027-02-08 08:00:00')])
        self.assertEqual(set(orders.mapped('state')), {'draft'})
        self.assertEqual(sum(orders.workorder_ids.mapped('duration_expected')), 7 * 480)
        # the orders cover the week, so nothing is ordered twice
        self.assertEqual(self._numbers(schedule), (500, 500, 0, 0))
        self.assertAlmostEqual(schedule.load, 1.0)
        self.assertEqual(schedule.line_ids.status, 'covered')
        with self.assertRaisesRegex(UserError, 'Nothing to make'):
            schedule.action_create_orders()

    def test_only_usable_stock_counts(self):
        self._stock(50, 'released', 60)
        self._stock(70, 'on_hold', 60)
        self._stock(80, 'rejected', 60)
        self._stock(90, 'released', 5)  # expires before the second week
        self._stock(40, 'quarantine', 60)
        self.assertEqual(self._numbers(self._schedule(self.week1, 200)), (140, 40, 20, 0))
        # the first week takes the 90 that expire first and 40 of the others, and orders the 20 it misses
        self.assertEqual(self._numbers(self._schedule(self.week2, 100)), (0, 0, 100, 0))

    def test_expired_stock_is_not_carried_to_a_later_week(self):
        self._stock(90, 'released', 5)
        self.assertEqual(self._numbers(self._schedule(self.week2, 100)), (0, 0, 100, 0))

    def _life(self, schedule):
        schedule.line_ids.invalidate_recordset()
        line = schedule.line_ids
        return line.stock_qty, line.left_out_qty, line.to_make_qty

    def test_minimum_days_left(self):
        self.biscuit.fp_min_days_left = 60
        self._stock(300, days=70)
        self._stock(200, days=40)  # not expired, but the supermarket refuses it
        first = self._schedule(self.week1, 0)
        self.assertEqual(first.line_ids.min_days_left, 60)
        first.line_ids.need_qty = 1000
        self.assertEqual(self._life(first), (300, 200, 700))
        self.assertTrue(first.has_left_out)
        first.line_ids.min_days_left = 40  # exactly the days asked is enough
        self.assertEqual(self._life(first), (500, 0, 500))
        first.line_ids.min_days_left = 41
        self.assertEqual(self._life(first), (300, 200, 700))
        first.unlink()
        # one week later there are 63 and 33 days left, two weeks later 56 and 26
        self.assertEqual(self._life(self._schedule(self.week2, 1000)), (300, 200, 700))
        self.env['fp.production.schedule'].search([('week_start', '=', self.week2)]).unlink()
        self.assertEqual(self._life(self._schedule(self.week3, 1000)), (0, 500, 1000))

    def test_older_stock_goes_to_who_accepts_it(self):
        self._stock(300, days=80)
        self._stock(200, days=40)
        self._schedule(self.week1, 100, min_days_left=60)
        # the strict week took 100 of the fresh lot, so 200 of each are left
        self.assertEqual(self._life(self._schedule(self.week2, 450)), (400, 0, 50))

    def test_days_left_of_what_is_waiting_and_made(self):
        self._stock(100, 'quarantine', days=40)
        self._stock(100, 'quarantine', days=80)
        schedule = self._schedule(self.week2, 700, min_days_left=60)
        self.assertEqual((self._life(schedule), schedule.line_ids.early_qty), ((100, 100, 600), 100))
        # made one week earlier it has 83 days left
        schedule.line_ids.min_days_left = 83
        self.assertEqual((self._life(schedule), schedule.line_ids.early_qty), ((0, 200, 700), 200))
        schedule.line_ids.min_days_left = 84
        self.assertEqual((self._life(schedule), schedule.line_ids.early_qty), ((0, 200, 700), 0))
        self._create_orders(schedule)
        self.assertEqual(schedule.production_ids.mapped('product_qty'), [700])
        self.assertEqual(schedule.line_ids.making_qty, 700)

    def test_lot_without_expiry_date(self):
        lot = self._stock(100)
        lot.write({'expiration_date': False, 'removal_date': False})
        schedule = self._schedule(self.week1, 150)
        self.assertEqual(self._life(schedule), (100, 0, 50))
        schedule.line_ids.min_days_left = 10  # nobody knows how old it is
        self.assertEqual(self._life(schedule), (0, 100, 150))

    def test_minimum_days_left_must_be_possible(self):
        with self.assertRaisesRegex(ValidationError, 'only lasts 90 days'):
            self.biscuit.fp_min_days_left = 90
        with self.assertRaisesRegex(ValidationError, 'only lasts 90 days'), self.env.cr.savepoint():
            self._schedule(self.week1, 10, min_days_left=120)
        with self.assertRaisesRegex(ValidationError, 'cannot be negative'), self.env.cr.savepoint():
            self._schedule(self.week1, 10, min_days_left=-1)
        self.cracker.use_expiration_date = False
        with self.assertRaisesRegex(ValidationError, 'has no shelf life'), self.env.cr.savepoint():
            self._schedule(self.week1, 10, self.cracker, min_days_left=5)

    def test_short_life_is_not_made_early(self):
        self.biscuit.expiration_time = 4
        schedule = self._schedule(self.week2, 700)
        self.assertEqual(self._numbers(schedule), (0, 0, 700, 0))
        self.assertEqual(self._create_orders(schedule).full, '700.00 kg of Schedule Biscuit')
        self.assertEqual(schedule.production_ids.mapped('product_qty'), [700])

    def test_no_earlier_room(self):
        schedule = self._schedule(self.week1, 700)
        self.assertEqual(self._numbers(schedule), (0, 0, 700, 0))
        self._schedule(self.week2, 500, self.cracker).action_create_orders()
        later = self._schedule(self.week3, 1100, self.cracker)
        self.assertEqual(self._numbers(later), (0, 0, 1100, 600))
        with self.assertRaisesRegex(UserError, 'Nothing to make'):
            self.env['fp.production.schedule'].search([('week_start', '=', self.week2)]).action_create_orders()
        # both earlier weeks are full: everything stays in its own week, after a warning
        wizard = self._create_orders(later)
        self.assertEqual((wizard.early, wizard.full), ('', '600.00 kg of Schedule Cracker'))
        self.assertEqual(later.production_ids.mapped('product_qty'), [1100])

    def test_full_line_this_week_asks_first(self):
        schedule = self._schedule(self.week1, 700)
        self.assertEqual(self._create_orders(schedule).full, '700.00 kg of Schedule Biscuit')
        self.assertEqual(schedule.production_ids.product_qty, 700)

    def test_continue_with_the_valid_lines(self):
        self.cracker_bom.active = False
        schedule = self._schedule(self.week2, 100)
        schedule.line_ids = [Command.create({'product_id': self.cracker.id, 'need_qty': 40})]
        wizard = self._create_orders(schedule)
        self.assertEqual((wizard.skipped, wizard.order_count), ('40.00 kg of Schedule Cracker', 1))
        self.assertEqual(schedule.production_ids.product_id, self.biscuit)
        # nothing valid is left: there is nothing to continue with
        with self.assertRaisesRegex(UserError, 'have no active recipe:\nSchedule Cracker'):
            schedule.action_create_orders()

    def test_products_share_the_line(self):
        schedule = self._schedule(self.week2, 300)
        schedule.line_ids = [Command.create({'product_id': self.cracker.id, 'need_qty': 300})]
        biscuit, cracker = schedule.line_ids
        self.assertEqual((biscuit.early_qty, cracker.early_qty), (0, 100))
        self.assertAlmostEqual(biscuit.load, 1.2)
        self.assertAlmostEqual(cracker.load, 1.2)

    def test_earlier_week_first(self):
        first, second = self._schedule(self.week1, 300), self._schedule(self.week2, 200)
        with self.assertRaisesRegex(UserError, 'Create the orders of Week 5'):
            second.action_create_orders()
        first.action_create_orders()
        second.action_create_orders()
        self.assertEqual(first.production_ids.product_qty, 300)
        self.assertEqual(second.production_ids.product_qty, 200)

    def _finish(self, order, quantity):
        order.action_confirm()
        order.lot_producing_ids = [Command.create({'name': f'B-{order.id}', 'product_id': order.product_id.id})]
        order.qty_producing = quantity
        order._set_qty_producing()
        order.move_raw_ids.picked = True
        result = order.with_context(skip_backorder=True, mo_ids_to_backorder=order.ids).button_mark_done()
        self.assertEqual(order.state, 'done', result)
        order.lot_producing_ids.sudo().fp_qa_state = 'released'

    def _deliver(self, quantity):
        move = self.env['stock.move'].create({
            'product_id': self.biscuit.id, 'product_uom_qty': quantity, 'product_uom': self.kg_uom.id,
            'location_id': self.plant.lot_stock_id.id,
            'location_dest_id': self.env.ref('stock.stock_location_customers').id})
        move._action_confirm()
        move._action_assign()
        move.picked = True
        move._action_done()
        self.assertEqual(move.quantity, quantity)

    def test_production_reports_back(self):
        first = self._schedule(self.week1, 500)
        first.action_create_orders()
        self._finish(first.production_ids, 450)
        # Odoo keeps the missing 50 as a backorder of the same week
        self.assertEqual(first.production_ids.sorted('id').mapped('product_qty'), [450, 50])
        self.assertEqual(self._numbers(first), (450, 50, 0, 0))
        self._deliver(450)  # what was delivered was part of the need: it is not made again
        self.assertEqual(self._numbers(first), (450, 50, 0, 0))

        second = self._schedule(self.week2, 200)
        with freeze_time('2027-02-08 00:00:00'):
            first.invalidate_recordset()
            self.assertTrue(first.is_past)
            self.assertEqual(first.line_ids.made_qty, 450)
            # the 50 of last week are still owed, and still being made
            self.assertEqual(self._numbers(second), (0, 50, 200, 0))
            self.assertEqual(second.line_ids.carried_qty, 50)
            with self.assertRaisesRegex(UserError, 'This week is over'):
                first.action_create_orders()

    def test_recipe_fills_the_order(self):
        _recipe, version = self._active_version()
        schedule = self._schedule(self.week2, 250, self.finished_product)
        schedule.action_create_orders()
        order = schedule.production_ids
        self.assertEqual((order.bom_id, order.fp_recipe_version_id), (version.bom_id, version))
        order.action_confirm()
        self.assertEqual(len(order.fp_stage_ids), len(version.stage_ids))
        self.assertTrue(order.fp_batch_number)

    def test_plan_keeps_the_week(self):
        schedule = self._schedule(self.week2, 300)
        schedule.line_ids = [Command.create({'product_id': self.cracker.id, 'need_qty': 200})]
        schedule.action_create_orders()
        unscheduled = self.env['mrp.production'].create({
            'product_id': self.biscuit.id, 'bom_id': self.bom.id, 'product_qty': 100})
        orders = schedule.production_ids.sorted('id')
        (orders | unscheduled).action_confirm()
        (orders | unscheduled).button_plan()
        # one after the other: three days and then two days of 8 hours
        self.assertEqual([(str(work.date_start), str(work.date_finished)) for work in orders.workorder_ids], [
            ('2027-02-08 08:00:00', '2027-02-10 16:00:00'), ('2027-02-11 08:00:00', '2027-02-12 16:00:00')])
        self.assertEqual(str(unscheduled.workorder_ids.date_start), '2027-02-01 08:00:00')

    def test_week_in_company_time(self):
        self.env.company.partner_id.tz = 'Asia/Kolkata'
        # Sunday evening in UTC is Monday in India
        self.env['mrp.production'].create([{
            'product_id': self.biscuit.id, 'bom_id': self.bom.id, 'product_qty': quantity, 'date_start': start,
        } for quantity, start in ((10, '2027-02-07 18:00:00'), (20, '2027-02-07 19:00:00'))])
        self.assertEqual(self._schedule(self.week2, 50).line_ids.making_qty, 20)

    def test_production_line_can_be_changed(self):
        self.line1.resource_calendar_id = self.oven.resource_calendar_id
        self.line1.time_efficiency = 200  # twice as fast
        schedule = self._schedule(self.week2, 600)
        line = schedule.line_ids
        self.assertEqual((line.workcenter_id, line.early_qty), (self.oven, 100))
        self.assertAlmostEqual(line.load, 1.2)
        line.workcenter_id = self.line1
        self.assertEqual(line.early_qty, 0)
        self.assertAlmostEqual(line.load, 0.6)
        schedule.action_create_orders()
        order = schedule.production_ids
        self.assertEqual((order.fp_workcenter_id, order.fp_production_area_id), (self.line1, self.area))
        self.assertEqual((order.workorder_ids.workcenter_id, order.workorder_ids.duration_expected), (self.line1, 1440))
        order.action_confirm()
        order.button_plan()
        self.assertEqual((order.workorder_ids.workcenter_id, str(order.workorder_ids.date_start)),
                         (self.line1, '2027-02-08 08:00:00'))
        # on the order itself: the work orders follow its line, and go back to the recipe's without one
        order.fp_workcenter_id = self.line2
        self.assertEqual(order.workorder_ids.workcenter_id, self.line2)
        order.fp_workcenter_id = False
        self.assertEqual(order.workorder_ids.workcenter_id, self.oven)

    def test_line_of_another_plant(self):
        plant = self.env['stock.warehouse'].create({'name': 'Second plant', 'code': 'FP2'})
        self.line2.write({'area_id': False, 'plant_id': plant.id})
        schedule = self._schedule(self.week2, 100)
        schedule.line_ids.workcenter_id = self.line2
        schedule.action_create_orders()
        self.assertEqual((schedule.production_ids.fp_plant_id, schedule.production_ids.picking_type_id),
                         (plant, plant.manu_type_id))

    def test_recipe_on_two_lines(self):
        self.bom.operation_ids = [Command.create({
            'name': 'Pack', 'workcenter_id': self.line2.id, 'time_mode': 'manual', 'time_cycle_manual': 60})]
        schedule = self._schedule(self.week2, 100)
        self.assertFalse(schedule.line_ids.workcenter_id)
        schedule.action_create_orders()
        self.assertEqual(schedule.production_ids.workorder_ids.workcenter_id, self.oven | self.line2)

    def test_only_food_products_can_be_chosen(self):
        carcass, flour, dough, table = self.env['product.product'].create([
            {'name': 'Schedule Carcass', 'fp_is_food': True},
            {'name': 'Schedule Flour', 'fp_is_food': True, 'fp_is_ingredient': True},
            {'name': 'Schedule Dough', 'fp_is_food': True, 'fp_is_ingredient': True},
            {'name': 'Schedule Table'}])
        self.env['mrp.bom'].create([
            {'product_tmpl_id': product.product_tmpl_id.id, 'product_qty': 1} for product in (dough, table)])
        field = self.env['fp.production.schedule.line']._fields['product_id']
        shown = self.env['product.product'].search(safe_eval(field.domain))
        self.assertEqual(shown & (carcass | flour | dough | table | self.biscuit), carcass | dough | self.biscuit)
        self.assertEqual(self._schedule(self.week1, 5, carcass).line_ids.status, 'no_recipe')

    def test_no_recipe(self):
        self.bom.active = False
        schedule = self._schedule(self.week1, 10)
        self.assertEqual(schedule.line_ids.status, 'no_recipe')
        with self.assertRaisesRegex(UserError, 'have no active recipe'):
            schedule.action_create_orders()

    def test_form_and_rights(self):
        self._stock(300)
        supervisor = self.env['res.users'].create({
            'name': 'Planner', 'login': 'fp_schedule_planner', 'tz': 'UTC', 'group_ids': [Command.set([
                self.env.ref('fp_planning.group_fp_planning_supervisor').id, self.env.ref('mrp.group_mrp_user').id])]})
        with Form(self.env['fp.production.schedule'].with_user(supervisor)) as form:
            self.assertEqual(form.week_start, self.week1)
            form.week_start = '2027-02-11'  # a Thursday
            self.assertEqual(form.week_start, self.week2)
            with form.line_ids.new() as line:
                line.product_id = self.biscuit
                line.need_qty = 1000
                self.assertEqual((line.stock_qty, line.to_make_qty, line.early_qty), (300, 700, 200))
        schedule = form.record
        self._create_orders(schedule)
        self.assertEqual(schedule.order_count, 2)
        # the next week gets the same products
        self.assertEqual(self._schedule(self.week1, 1).copy().week_start, self.week3)
        supervisor.group_ids -= self.env.ref('mrp.group_mrp_user')
        with self.assertRaises(AccessError):  # manufacturing orders are for manufacturing users
            self._schedule(self.week2 + 5 * WEEK, 10, self.cracker).with_user(supervisor).action_create_orders()
        reader = self.operator
        self.assertEqual(schedule.with_user(reader).line_ids.need_qty, 1000)
        self.assertFalse(self.env['fp.production.schedule'].with_user(reader).has_access('create'))
