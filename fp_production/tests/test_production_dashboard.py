# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

from freezegun import freeze_time

from odoo import fields
from odoo.tests import HttpCase, tagged

from odoo.addons.fp_production.models.mrp_production import production_workflow

from .common import FpProductionCommon


class FpProductionDashboardCommon(FpProductionCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        weigh_group = cls.env.ref('fp_production.group_fp_weigh_dispense', raise_if_not_found=False)
        if weigh_group:
            cls.env.ref('base.group_user').sudo().implied_ids -= weigh_group
        cls.Dashboard = cls.env['fp.production.dashboard'].with_user(cls.operator)

    def _floor(self):
        """One order in each place: draft, ready to start on line 3, running on line 1 and produced on line 2."""
        _recipe, version = self._active_version()
        draft = self._order(version=version)
        ready = self._order(version=version, fp_workcenter_id=self.line3.id)
        ready.action_confirm()
        running = self._order(version=version, fp_workcenter_id=self.line1.id, fp_shift='morning')
        running.action_confirm()
        running.fp_stage_ids.sorted('sequence')[0].with_user(self.operator).action_start()
        done = self._order(version=version, fp_workcenter_id=self.line2.id)
        done.action_confirm()
        self._run_all_stages(done)
        done.button_mark_done()
        return draft, ready, running, done

    def _now(self, data):
        return {card['key']: card['value'] for card in data['now']}

    def _attention(self, data):
        return {item['key']: item['value'] for item in data['attention']}


@tagged('post_install', '-at_install')
class TestProductionDashboard(FpProductionDashboardCommon):

    def test_orders_on_the_floor(self):
        before = self._now(self.Dashboard.get_data('today'))
        draft, ready, running, done = self._floor()
        data = self.Dashboard.get_data('today')
        now = self._now(data)
        self.assertEqual({key: now[key] - before[key] for key in now},
                         {'draft': 1, 'confirmed': 1, 'in_progress': 1, 'qc': 1, 'hold': 0},
                         "the produced order waits for its finished-goods check")
        Order = self.env['mrp.production']
        for card, order in zip(data['now'], (draft, ready, running, done)):
            self.assertIn(order, Order.search(card['action']['domain']), card['key'])

        # line 1: the running order, its current stage and the line itself
        data = self.Dashboard.get_data('today', line_id=self.line1.id)
        self.assertEqual(data['line_id'], self.line1.id)
        self.assertEqual(data['running']['total'], 1)
        row = data['running']['rows'][0]
        self.assertEqual((row['id'], row['stage'], row['stages_done'], row['stages_total'], row['status']),
                         (running.id, 'Mixing', 0, 2, 'progress'))
        self.assertEqual((row['shift'], row['batch'], row['line']),
                         ('Morning', running.fp_lot_id.name, self.line1.display_name))
        lines = data['lines_running']
        self.assertEqual((lines['busy'], lines['total'], lines['pct']), (1, 1, 100))
        self.assertEqual(self.env['fp.process.stage'].search(lines['action']['domain']),
                         running.fp_stage_ids.sorted('sequence')[0])
        tile = data['floor'][0]
        self.assertEqual((tile['status'], tile['order'], tile['stage']), ('running', running.name, 'Mixing'))
        self.assertEqual([stage['state'] for stage in row['stages']], ['in_progress', 'pending'])
        # line 3 has only an order that has not started
        data = self.Dashboard.get_data('today', line_id=self.line3.id)
        self.assertFalse(data['running']['rows'])
        self.assertEqual((data['lines_running']['busy'], data['lines_running']['pct']), (0, 0))
        self.assertEqual((data['floor'][0]['status'], data['floor'][0]['order']), ('idle', ready.name),
                         "the order that comes next on the free work center")

    def test_deviation_shows_the_hold(self):
        _draft, _ready, running, _done = self._floor()
        self.assertEqual(self._now(self.Dashboard.get_data('today', line_id=self.line1.id))['hold'], 0)
        self._read(running.fp_stage_ids.sorted('sequence')[0], 82.0)
        data = self.Dashboard.get_data('today', line_id=self.line1.id)
        self.assertEqual(self._now(data)['hold'], 1)
        self.assertTrue(data['now'][-1]['alert'])
        self.assertEqual(data['running']['rows'][0]['status'], 'hold')
        self.assertEqual(self._attention(data)['deviations'], 1)
        self.assertEqual((data['kpis']['readings']['value'], data['kpis']['readings']['deviations'],
                          data['kpis']['readings']['in_limit_pct']), (1, 1, 0.0))
        hold_action = data['now'][-1]['action']
        self.assertEqual(self.env['mrp.production'].search(hold_action['domain']), running)

    def test_period_figures(self):
        _draft, _ready, _running, done = self._floor()
        data = self.Dashboard.get_data('today', line_id=self.line2.id)
        kpis = data['kpis']
        self.assertEqual((kpis['produced']['value'], kpis['produced']['qty'], kpis['produced']['uom']),
                         (1, 250.0, self.kg_uom.name))
        self.assertIsNone(kpis['produced']['trend'], "nothing was produced in the previous period")
        self.assertEqual(kpis['stages']['value'], 2)
        self.assertEqual((kpis['stages']['timed'], kpis['stages']['on_time'], kpis['stages']['on_time_pct']),
                         (2, 2, 100))
        self.assertEqual(self.env['fp.process.stage'].search(kpis['stages']['action']['domain']),
                         done.fp_stage_ids)
        readings = done.fp_stage_ids.reading_ids
        self.assertEqual((kpis['readings']['value'], kpis['readings']['deviations'],
                          kpis['readings']['in_limit_pct']), (len(readings), 0, 100.0))
        self.assertEqual(kpis['qc']['total'], 0, "the finished-goods check is not validated yet")
        self.assertEqual(self._attention(data)['checks'], 1)
        self.assertEqual(len(data['chart']['bars']), 7)
        self.assertEqual((data['chart']['bars'][-1]['today'], data['chart']['bars'][-1]['value']), (True, 1))
        self.assertEqual([(top['name'], top['qty'], top['count']) for top in data['top']],
                         [(self.finished_product.display_name, 250.0, 1)])

        self._record_qc(done.fp_qc_check_ids, 3.0)
        data = self.Dashboard.get_data('today', line_id=self.line2.id)
        self.assertEqual((data['kpis']['qc']['passed'], data['kpis']['qc']['failed'], data['kpis']['qc']['pass_pct']),
                         (1, 0, 100.0))
        self.assertEqual(self._attention(data)['checks'], 0)
        self.assertEqual(self._now(data)['qc'], 0, "the order is done once its check passed")

        # produced 10 days ago: out of today and of the last 7 days, inside the last 30 days
        done.sudo().write({'date_finished': fields.Datetime.now() - timedelta(days=10)})
        for period, expected in (('today', 0), ('7', 0), ('30', 1), ('90', 1)):
            data = self.Dashboard.get_data(period, line_id=self.line2.id)
            self.assertEqual(data['kpis']['produced']['value'], expected, period)
            self.assertEqual(data['chart']['total'], expected, period)
        self.assertEqual(self.Dashboard.get_data('30', line_id=self.line2.id)['chart']['daily'], False)
        # the 7 days before the last 7 days hold it: the trend compares with them
        done.sudo().write({'date_finished': fields.Datetime.now() - timedelta(days=9)})
        self.assertEqual(self.Dashboard.get_data('7', line_id=self.line2.id)['kpis']['produced']['trend'], -100.0)
        other = self._order(version=done.fp_recipe_version_id, fp_workcenter_id=self.line2.id)
        other.action_confirm()
        self._run_all_stages(other)
        other.button_mark_done()
        produced = self.Dashboard.get_data('7', line_id=self.line2.id)['kpis']['produced']
        self.assertEqual((produced['value'], produced['trend']), (1, 0.0))

    def test_oee_yield_waste_and_downtime(self):
        """The figures of the period are the ones of the OEE and Yield and Loss reports."""
        _draft, _ready, running, done = self._floor()
        empty = self.Dashboard.get_data('today', line_id=self.line3.id)['kpis']
        self.assertEqual((empty['oee']['value'], empty['yield']['value'], empty['downtime']['minutes']), (None, None, 0))

        mixing = running.fp_stage_ids.sorted('sequence')[0]
        now = fields.Datetime.now()
        with freeze_time(now + timedelta(minutes=5)):
            mixing.with_user(self.operator)._fp_stop(self.env.ref('mrp.block_reason1'))
            tile = self.Dashboard.get_data('today', line_id=self.line1.id)['floor'][0]
            self.assertEqual((tile['status'], tile['order']), ('stopped', running.name))
        with freeze_time(now + timedelta(minutes=15)):
            mixing.with_user(self.operator).action_restart()
            mixing.with_user(self.operator).write({'waste_ids': [(0, 0, {
                'category_id': self.env.ref('fp_production.waste_cat_rejects').id, 'qty': 10.0})]})
            mixing.waste_ids.sudo().write({'material_unit_cost': 3.0})
            self._read(mixing, 65.0)
            mixing.with_user(self.operator).write(
                {'output_qty': 240.0, 'loss_reason_id': self.env.ref('fp_base.loss_spillage').id})
        with freeze_time(now + timedelta(minutes=20)):
            mixing.with_user(self.operator).action_complete()
            # over a week, so that a test that runs around midnight still holds the stage
            data = self.Dashboard.get_data('7', line_id=self.line1.id)
        kpis = data['kpis']
        self.assertEqual(kpis['oee']['count'], 1)
        for key, field in (('value', 'oee_pct'), ('availability', 'availability_pct'),
                           ('performance', 'performance_pct'), ('quality', 'quality_pct')):
            self.assertAlmostEqual(kpis['oee'][key], mixing[field], delta=0.06, msg=key)
        self.assertLess(kpis['oee']['availability'], 60)
        self.assertEqual(kpis['yield']['value'], 96.0)
        self.assertEqual((kpis['downtime']['minutes'], kpis['downtime']['stops']), (10, 1))
        self.assertEqual(sum(kpis['downtime']['spark']), 10)
        self.assertEqual(self.env['fp.process.stage'].search(kpis['downtime']['action']['domain']), mixing)
        waste = mixing.waste_ids
        self.assertAlmostEqual(kpis['waste']['cost'], waste.total_cost)
        self.assertGreaterEqual(waste.material_cost, 30.0)
        self.assertEqual(self.env['fp.production.waste'].search(kpis['waste']['action']['domain']), waste)
        self.assertEqual((data['chart']['started'], data['chart']['total']), (1, 0))
        # the other work center keeps its own figures
        other = self.Dashboard.get_data('7', line_id=self.line2.id)['kpis']
        self.assertEqual((other['oee']['count'], other['waste']['cost']), (len(done.fp_stage_ids), 0))

    def test_items_that_need_attention(self):
        _draft, ready, running, _done = self._floor()
        mixing = running.fp_stage_ids.sorted('sequence')[0]
        before = self._attention(self.Dashboard.get_data('today'))
        self._read(mixing, 65.0, confirm=False)
        with production_workflow():
            mixing.sudo().write({'date_start': fields.Datetime.now() - timedelta(hours=30),
                                 'expected_duration': 45.0})
        self.assertEqual(self._attention(self.Dashboard.get_data('today', line_id=self.line3.id))['late'], 0,
                         "an order planned a moment ago is not late")
        ready.date_start = fields.Datetime.now() - timedelta(days=1)
        data = self.Dashboard.get_data('today')
        after = self._attention(data)
        self.assertEqual({key: after[key] - before[key] for key in after},
                         {'deviations': 0, 'checks': 0, 'draft_readings': 1, 'overrun': 1, 'late': 1})
        items = {item['key']: item for item in data['attention']}
        self.assertTrue(items['overrun']['alert'])
        self.assertIn(mixing, self.env['fp.process.stage'].search(items['overrun']['action']['domain']))
        self.assertIn(ready, self.env['mrp.production'].search(items['late']['action']['domain']))

    def test_filters_and_access(self):
        self._floor()
        data = self.Dashboard.get_data('nonsense', plant_id=987654321, line_id=987654321)
        self.assertEqual((data['period'], data['plant_id'], data['line_id']), ('7', False, False),
                         "an unknown period, plant or line falls back to the defaults")
        data = self.Dashboard.get_data('7', plant_id=self.plant.id)
        self.assertEqual(data['plant_id'], self.plant.id)
        self.assertEqual({ln['id'] for ln in data['lines']} & set((self.line1 | self.line2 | self.line3).ids),
                         set((self.line1 | self.line2 | self.line3).ids))
        self.assertGreaterEqual(self._now(data)['in_progress'], 1)
        # an operator reads the orders but does not create them
        keys = [quick['key'] for quick in data['quick']]
        self.assertNotIn('new', keys)
        self.assertIn('stages', keys)
        self.operator.group_ids = [(4, self.env.ref('mrp.group_mrp_user').id)]
        self.assertIn('new', [quick['key'] for quick in self.Dashboard.get_data('7')['quick']])
        employee = self.env['res.users'].create({
            'name': 'Office', 'login': 'fp_dash_office',
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id])]})
        self.assertEqual(self.env['fp.production.dashboard'].with_user(employee).get_data('7'), {'no_access': True})
        menus = self.env['ir.ui.menu'].with_user(self.operator)._visible_menu_ids()
        self.assertIn(self.env.ref('fp_production.menu_fp_production_dashboard').id, menus)


@tagged('post_install', '-at_install')
class TestProductionDashboardTour(FpProductionDashboardCommon, HttpCase):

    def test_dashboard_tour(self):
        self._floor()
        self.env.ref('base.user_admin').group_ids += (
            self.env.ref('fp_base.group_fp_manager') + self.env.ref('mrp.group_mrp_user'))
        self.start_tour('/odoo/action-fp_production.action_fp_production_dashboard',
                        'fp_production_dashboard_tour', login='admin', timeout=180)
