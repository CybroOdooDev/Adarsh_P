# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import api, models
from odoo.tests import tagged

from .common import FpCommon


@tagged('post_install', '-at_install')
class TestRegistries(FpCommon):

    def test_cost_line_totals(self):
        lot = self.lot
        self.env['fp.cost.line'].register(lot, 'material', 100.0, 'Flour', 'fp_production', quantity=50)
        self.env['fp.cost.line'].register(lot, 'material', 20.0, 'Sugar', 'fp_production')
        self.env['fp.cost.line'].register(lot, 'labour', 35.0, 'Shift', 'fp_workforce')
        self.assertEqual(self.env['fp.cost.line'].totals_for(lot), {'material': 120.0, 'labour': 35.0})

    def test_providers_default_empty(self):
        self.assertEqual(self.env['fp.section.provider'].get_sections(self.lot), [])
        self.assertEqual(self.env['fp.score.provider'].get_scores(self.env.company.partner_id), [])

    def test_alert_reaches_role_and_respects_mute(self):
        hold = self.env['fp.hold'].create_hold(self.lot, 'manual', 'fp_base', 'x')
        users = self.env['fp.alert'].notify('lot_on_hold', hold)
        self.assertIn(self.qa_user, users)
        self.assertTrue(hold.activity_ids.filtered(lambda a: a.user_id == self.qa_user))
        near = self.env.ref('fp_base.alert_near_expiry')
        self.qa_user.fp_muted_event_ids = near
        self.assertNotIn(self.qa_user, self.env['fp.alert'].notify('near_expiry', hold))
        critical = self.env.ref('fp_base.alert_lot_on_hold')
        self.qa_user.fp_muted_event_ids = critical | near
        self.assertIn(self.qa_user, self.env['fp.alert'].notify('lot_on_hold', hold), "critical alerts cannot be muted")

    def test_signature_placeholder_exists(self):
        self.assertTrue(self.env.ref('fp_base.fp_signature_block'))
