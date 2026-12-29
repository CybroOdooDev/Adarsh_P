# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import FpSafetyCommon


@tagged('post_install', '-at_install')
class TestComplianceItem(FpSafetyCommon):

    def setUp(self):
        super().setUp()
        self.today = fields.Date.context_today(self.env['fp.compliance.item'])

    def _item(self, days, **extra):
        values = {'name': 'FSSAI licence', 'item_type': 'licence', 'expiry_date': self.today + timedelta(days=days)}
        values.update(extra)
        return self.env['fp.compliance.item'].create(values)

    def test_states(self):
        self.assertEqual(self._item(90).expiry_state, 'valid')
        self.assertEqual(self._item(10).expiry_state, 'due')
        self.assertEqual(self._item(-1).expiry_state, 'expired')

    def test_search_state(self):
        expired = self._item(-5)
        valid = self._item(200)
        found = self.env['fp.compliance.item'].search([('expiry_state', '=', 'expired')])
        self.assertIn(expired, found)
        self.assertNotIn(valid, found)

    def test_renewal_closes_old_item(self):
        old = self._item(5, issue_date=self.today - timedelta(days=360))
        action = old.action_renew()
        context = action['context']
        new = self.env['fp.compliance.item'].create({
            'name': context['default_name'], 'item_type': context['default_item_type'],
            'previous_id': context['default_previous_id'], 'issue_date': context['default_issue_date'],
            'expiry_date': context['default_expiry_date']})
        self.assertEqual(old.state, 'renewed')
        self.assertEqual(old.renewed_by_id, new)
        self.assertGreater(new.expiry_date, old.expiry_date)
        self.assertEqual(old.expiry_state, 'closed')
        with self.assertRaises(UserError):
            old.action_renew()

    def test_expiry_before_issue_refused(self):
        with self.assertRaises(UserError):
            self._item(10, issue_date=self.today + timedelta(days=20))

    def test_cron_runs(self):
        self._item(0)
        self._item(-7)
        self.env['fp.compliance.item']._cron_fp_expiry_alerts()
