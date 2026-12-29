import json
from datetime import date, timedelta

from odoo.tests import tagged
from odoo.tests.common import HttpCase, TransactionCase

from .collection_transfer_common import new_dispatch


@tagged('post_install', '-at_install')
class TestCollectionDashboard(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        today = date.today()
        cls.warehouse = env['stock.warehouse'].search([('company_id', '=', env.company.id)], limit=1)
        shift = env.ref('fp_procurement.collection_shift_morning')
        cls.product = env['product.product'].create({
            'name': 'Dash Milk', 'type': 'consu', 'is_storable': True, 'purchase_ok': True,
            'fp_farmer_collectable': True, 'supplier_taxes_id': [(6, 0, [])],
        })
        group = env.ref
        cls.clerk = env['res.users'].create({
            'name': 'Dash Clerk', 'login': 'dash_clerk',
            'group_ids': [(6, 0, group('fp_procurement.group_collection_clerk').ids)]})
        cls.supervisor = env['res.users'].create({
            'name': 'Dash Supervisor', 'login': 'dash_supervisor',
            'group_ids': [(6, 0, group('fp_procurement.group_collection_supervisor').ids)]})
        Centre = env['fp.collection.centre']
        cls.centre_a = Centre.create({'name': 'Dash A', 'code': 'DA', 'warehouse_id': cls.warehouse.id,
                                      'user_ids': [(6, 0, cls.clerk.ids)]})
        cls.centre_b = Centre.create({'name': 'Dash B', 'code': 'DB', 'warehouse_id': cls.warehouse.id})
        farmers = env['res.partner'].create([
            {'name': 'Dash F1', 'is_farmer': True, 'collection_centre_id': cls.centre_a.id},
            {'name': 'Dash F2', 'is_farmer': True, 'collection_centre_id': cls.centre_b.id},
        ])
        farmers.action_farmer_activate()
        cls.product.standard_price = 40.0
        Collection = env['fp.farmer.collection']
        for centre, farmer, qty in ((cls.centre_a, farmers[0], 100), (cls.centre_b, farmers[1], 60)):
            Collection.create({
                'collection_date': today, 'shift_id': shift.id, 'centre_id': centre.id, 'farmer_id': farmer.id,
                'product_id': cls.product.id, 'quantity': qty,
            }).action_confirm()
        cls.load = new_dispatch(env, cls.centre_a, cls.product, 100)

    def _actions(self, data):
        hero = data['hero']
        for key in ('collected', 'amount', 'rate', 'payout'):
            yield hero[key]['action']
        yield hero['payout']['button_action']
        for part in hero['payout']['parts']:
            yield part['action']
        for stat in data['stats']:
            yield stat['action']
        for section in data['sections']:
            for chart in section['charts']:
                if chart['action']:
                    yield chart['action']

    def test_manager_sees_everything(self):
        data = self.env['fp.collection.dashboard'].get_data('today', product_id=self.product.id)
        json.dumps(data)   # sent to the browser as is
        hero = data['hero']
        self.assertEqual(hero['collected']['value'], 160)
        self.assertIsNone(hero['collected']['trend'], 'nothing collected the day before')
        self.assertEqual(hero['amount']['value'], 6400)
        self.assertEqual(hero['amount']['bars'][-1]['value'], 6400)
        self.assertEqual(hero['rate']['value'], 40)
        self.assertEqual(hero['payout']['kind'], 'payout')
        self.assertEqual([p['key'] for p in hero['payout']['parts']], ['bank', 'cash', 'mobile'])
        self.assertEqual(data['load_counts']['dispatched'], 1)
        load = data['loads'][0]
        self.assertEqual((load['name'], load['state'], load['loaded'], load['open_id']),
                         (self.load.name, 'dispatched', 100, self.load.fp_arrival_picking_id.id))
        self.assertTrue(load['report_id'])
        self.assertIn('pending_dispatch', [s['key'] for s in data['stats']])
        for action in self._actions(data):
            if action and action.get('res_model'):
                self.env[action['res_model']].search(action.get('domain') or [])   # every link opens

    def test_trend_and_buckets(self):
        yesterday = date.today() - timedelta(days=1)
        self.env['fp.farmer.collection'].search([('product_id', '=', self.product.id),
                                                 ('quantity', '=', 100)]).with_context(
            fp_collection_force=True).write({'collection_date': yesterday})
        data = self.env['fp.collection.dashboard'].get_data('today', product_id=self.product.id)
        self.assertEqual(data['hero']['collected']['value'], 60)
        self.assertEqual(data['hero']['collected']['trend'], -40.0, '60 today against 100 yesterday')
        data = self.env['fp.collection.dashboard'].get_data('30', product_id=self.product.id)
        self.assertEqual(len(data['hero']['amount']['bars']), 7)
        self.assertEqual(sum(b['value'] for b in data['hero']['amount']['bars']), 6400)
        self.assertEqual(len(data['hero']['rate']['points']), 12)

    def test_route_transit_alerts(self):
        data = self.env['fp.collection.dashboard'].get_data('today', product_id=self.product.id)
        load = data['loads'][0]
        self.assertEqual((load['from_short'], load['to_kind'], load['stage'], load['progress']),
                         ('DA', 'plant', 2, 50))
        self.assertEqual([s['key'] for s in load['steps'] if s['done']], ['draft', 'loaded', 'dispatched'])
        self.assertEqual(set(data['transit']), {'week', 'month', 'all'})
        for transit in data['transit'].values():
            for action in transit['actions'].values():
                self.env[action['res_model']].search(action['domain'])
        self.assertEqual(data['alerts']['count'], 0, 'the load left today: not late yet')
        self.load.date_done = self.load.date_done - timedelta(days=2)
        data = self.env['fp.collection.dashboard'].get_data('today', product_id=self.product.id)
        self.assertEqual(data['alerts']['count'], 1, 'on the road for two days')
        self.assertTrue(data['loads'][0]['late'])
        self.assertTrue(data['range_label'])
        top = data['top_farmers']
        self.assertTrue(top['farmers'])
        qtys = [f['qty'] for f in top['farmers']]
        self.assertEqual(qtys, sorted(qtys, reverse=True))
        self.assertEqual(top['delivered'], len(top['farmers']))
        self.env[top['farmers'][0]['action']['res_model']].search(top['farmers'][0]['action']['domain'])

    def test_custom_dates(self):
        today = date.today()
        data = self.env['fp.collection.dashboard'].get_data(
            '7', False, self.product.id, str(today - timedelta(days=2)), str(today))
        self.assertEqual(data['period'], 'custom')
        self.assertEqual(data['date_from'], str(today - timedelta(days=2)))
        self.assertEqual(data['hero']['collected']['value'], 160)

    def test_centre_filter(self):
        data = self.env['fp.collection.dashboard'].get_data('7', self.centre_b.id, self.product.id)
        self.assertEqual(data['hero']['collected']['value'], 60)
        self.assertEqual(data['loads'], [], 'the load of centre A is not shown for centre B')

    def test_roles(self):
        Dashboard = self.env['fp.collection.dashboard']
        data = Dashboard.with_user(self.supervisor).get_data('today', product_id=self.product.id)
        self.assertEqual(data['hero']['payout']['kind'], 'stock', 'payments are for managers')
        self.assertEqual([s['key'] for s in data['sections']], ['collection', 'movement'])
        data = Dashboard.with_user(self.clerk).get_data('today', product_id=self.product.id)
        self.assertEqual(data['hero']['collected']['value'], 100, 'a clerk only sees their own centres')
        self.assertEqual([s['key'] for s in data['sections']], ['collection'])
        self.assertEqual([c['name'] for c in data['centres']], [self.centre_a.display_name])
        self.assertEqual([load['name'] for load in data['loads']], [self.load.name])


@tagged('post_install', '-at_install')
class TestCollectionDashboardTour(HttpCase):

    def test_dashboard_tour(self):
        env = self.env
        today = date.today()
        warehouse = env['stock.warehouse'].search([('company_id', '=', env.company.id)], limit=1)
        shift = env.ref('fp_procurement.collection_shift_morning')
        product = env['product.product'].create({
            'name': 'Tour Milk', 'type': 'consu', 'is_storable': True, 'purchase_ok': True,
            'fp_farmer_collectable': True, 'supplier_taxes_id': [(6, 0, [])],
        })
        # only this product is collectable, so "All Products" adds up the tour's figures only
        env['product.template'].search([('fp_farmer_collectable', '=', True),
                                        ('id', '!=', product.product_tmpl_id.id)]).fp_farmer_collectable = False
        # other deliveries of the last 30 days would add to the tour's figures
        env['fp.farmer.collection'].search([('collection_date', '>=', today - timedelta(days=40))]).with_context(
            fp_collection_force=True).write({'collection_date': date(2000, 1, 1)})
        # open loads already in the database would come first in the loads panel
        Picking = env['stock.picking']
        Picking.search([('fp_load_state', '=', 'draft')]).action_cancel()
        Picking.search([('fp_load_state', '=', 'dispatched')]).fp_arrival_picking_id.with_context(
            fp_cancel_arrival=True).action_cancel()
        centre_a = env['fp.collection.centre'].create({'name': 'Tour A', 'code': 'TA', 'warehouse_id': warehouse.id})
        centre_b = env['fp.collection.centre'].create({'name': 'Tour B', 'code': 'TB', 'warehouse_id': warehouse.id})
        farmers = env['res.partner'].create([
            {'name': 'Tour F1', 'is_farmer': True, 'collection_centre_id': centre_a.id},
            {'name': 'Tour F2', 'is_farmer': True, 'collection_centre_id': centre_b.id},
        ])
        farmers.action_farmer_activate()
        product.standard_price = 40.0
        for centre, farmer, qty in ((centre_a, farmers[0], 100), (centre_b, farmers[1], 60)):
            env['fp.farmer.collection'].create({
                'collection_date': today, 'shift_id': shift.id, 'centre_id': centre.id, 'farmer_id': farmer.id,
                'product_id': product.id, 'quantity': qty,
            }).action_confirm()
        new_dispatch(env, centre_a, product, 100)
        self.start_tour('/odoo/action-fp_procurement.action_fp_collection_dashboard',
                        'fp_collection_dashboard_tour', login='admin', timeout=180)
