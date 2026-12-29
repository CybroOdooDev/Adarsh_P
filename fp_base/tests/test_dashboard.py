# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo.exceptions import ValidationError
from odoo.tests import HttpCase, tagged

from .common import FpCommon


@tagged('post_install', '-at_install')
class TestDashboard(FpCommon):

    def _cards(self, user=None, **kw):
        kpi = self.env['fp.kpi'].with_user(user) if user else self.env['fp.kpi']
        dash = kpi.get_dashboard(**kw)
        return dash, {c['code']: c for s in dash['sections'] for c in s['tiles'] + s['charts']}

    def test_tiles_count_and_status(self):
        self.env['fp.hold'].create_hold(self.lot, 'manual', 'fp_base', 'x')
        __, cards = self._cards(self.qc_user)
        self.assertEqual(cards['open_holds']['value'], 1.0)
        self.assertEqual(cards['open_holds']['status'], 'warn')
        self.assertEqual(cards['critical_ncr']['value'], 0.0)
        self.assertEqual(cards['critical_ncr']['status'], 'ok')
        self.assertIn('near_expiry', cards)

    def test_sections_in_plant_order_and_empty_hidden(self):
        dash, __ = self._cards()
        keys = [s['key'] for s in dash['sections']]
        order = list(dict(self.env['fp.kpi']._fields['section'].selection))
        self.assertEqual(keys, sorted(keys, key=order.index))
        self.assertLessEqual({'stock', 'quality', 'safety'}, set(keys))
        self.assertTrue(all(s['tiles'] or s['charts'] for s in dash['sections']), "an empty section is not shown")

    def test_chart_groups_by_selection_and_many2one(self):
        self.env['fp.hold'].create_hold(self.lot, 'manual', 'fp_base', 'x')
        __, cards = self._cards()
        chart = cards['holds_by_reason']
        self.assertEqual(chart['values'], [1.0])
        self.assertEqual(len(chart['labels']), 1)
        trend = cards['holds_trend']
        self.assertEqual(sum(trend['values']), 1.0)
        status = cards['lots_by_status']
        self.assertEqual(status['type'], 'doughnut')

    def test_period_filter_applies_to_date_field(self):
        ncr = self.env['fp.ncr'].create({'description': 'old', 'severity': 'minor'})
        self.env.cr.execute("UPDATE fp_ncr SET create_date = now() - interval '60 days' WHERE id = %s", [ncr.id])
        ncr.invalidate_recordset()
        self.env['fp.ncr'].create({'description': 'new', 'severity': 'minor'})
        __, cards = self._cards(period_days=30)
        self.assertEqual(cards['ncr_raised']['value'], 1.0)
        __, cards = self._cards(period_days=90)
        self.assertEqual(cards['ncr_raised']['value'], 2.0)
        # an unknown period falls back to 30 days
        dash, __ = self._cards(period_days=5)
        self.assertEqual(dash['period_days'], 30)

    def test_card_visible_by_role(self):
        qa_group = self.env.ref('fp_base.group_fp_manager')
        self.env['fp.kpi'].create({
            'name': 'QA only', 'code': 'qa_only', 'res_model': 'fp.hold', 'section': 'safety', 'group_id': qa_group.id,
        })
        __, cards = self._cards(self.qc_user)
        self.assertNotIn('qa_only', cards)
        __, cards = self._cards(self.qa_user)
        self.assertIn('qa_only', cards)

    def test_module_registered_card_appears_in_its_section(self):
        self.env['fp.kpi'].create({
            'name': 'Output', 'code': 'x_output', 'res_model': 'stock.lot', 'section': 'production',
            'measure': 'count', 'unit': 'lots',
        })
        dash, cards = self._cards()
        self.assertIn('production', [s['key'] for s in dash['sections']])
        self.assertEqual(cards['x_output']['unit'], 'lots')

    def test_chart_needs_group_by(self):
        with self.assertRaises(ValidationError):
            self.env['fp.kpi'].create({'name': 'Bad', 'code': 'bad', 'res_model': 'fp.hold', 'kind': 'chart'})

    def test_open_card_returns_filtered_action(self):
        hold = self.env['fp.hold'].create_hold(self.lot, 'manual', 'fp_base', 'x')
        action = self.env.ref('fp_base.kpi_open_holds').action_open(30)
        chart_action = self.env.ref('fp_base.kpi_holds_by_reason').action_open(30)
        self.assertTrue(chart_action['views'])
        self.assertEqual(action['res_model'], 'fp.hold')
        self.assertIn(hold.id, self.env['fp.hold'].search(action['domain']).ids)


@tagged('post_install', '-at_install')
class TestDashboardTour(HttpCase):

    def test_dashboard_tour(self):
        lot = self.env['stock.lot'].create({
            'name': 'TOUR1', 'product_id': self.env['product.product'].create({'name': 'Tour', 'is_storable': True, 'tracking': 'lot'}).id,
        })
        self.env['fp.hold'].create_hold(lot, 'manual', 'fp_base', 'tour')
        self.env.ref('base.user_admin').group_ids += self.env.ref('fp_base.group_fp_manager')
        self.start_tour('/odoo/action-fp_base.fp_dashboard_action', 'fp_dashboard_tour', login='admin', timeout=120)


@tagged('post_install', '-at_install')
class TestProductFormTour(HttpCase):

    def test_product_form_tour(self):
        self.env.ref('base.user_admin').group_ids += self.env.ref('fp_base.group_fp_manager')
        self.start_tour('/odoo/action-fp_base.fp_product_action', 'fp_product_form_tour', login='admin', timeout=120)


@tagged('post_install', '-at_install')
class TestLotRejectTour(HttpCase):

    def test_lot_reject_from_form(self):
        self.env.ref('base.user_admin').group_ids += self.env.ref('fp_base.group_fp_manager')
        product = self.env['product.product'].create({
            'name': 'Tour Flour', 'is_storable': True, 'tracking': 'lot', 'fp_is_food': True})
        lot = self.env['stock.lot'].create({'name': 'TOUR1', 'product_id': product.id})
        self.start_tour(
            f'/odoo/action-stock.action_production_lot_form/{lot.id}', 'fp_lot_reject_tour',
            login='admin', timeout=120)
        lot.invalidate_recordset()
        self.assertEqual(lot.fp_qa_state, 'rejected')
