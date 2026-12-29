# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from .common import FpCommon


@tagged('post_install', '-at_install')
class TestExpirySecurity(FpCommon):

    def test_expired_lot_rejected_and_moved(self):
        self.product.product_tmpl_id.use_expiration_date = True
        lot = self.env['stock.lot'].create({
            'name': 'EXP1', 'product_id': self.product.id, 'company_id': self.company.id,
            'expiration_date': fields.Datetime.now() - timedelta(days=1),
        })
        lot.action_fp_release('ok')
        self._stock_lot(lot, 5)
        self.env['stock.lot']._cron_reject_expired()
        self.assertEqual(lot.fp_status, 'rejected')
        quants = self.env['stock.quant'].search([('lot_id', '=', lot.id), ('quantity', '>', 0)])
        self.assertTrue(quants.location_id.fp_is_blocked)
        # a second run does nothing and never raises
        self.assertEqual(self.env['stock.lot']._cron_reject_expired(), 0)

    def test_plant_domain_hides_other_plants(self):
        plant_a = self.env['stock.warehouse'].create({'name': 'Plant A', 'code': 'PLA'})
        plant_b = self.env['stock.warehouse'].create({'name': 'Plant B', 'code': 'PLB'})
        hold_a = self.env['fp.hold'].create_hold(self.lot, 'manual', 'fp_base', 'A', plant=plant_a)
        hold_b = self.env['fp.hold'].create_hold(self.lot, 'manual', 'fp_base', 'B', plant=plant_b)
        self.qa_user.write({'fp_all_plants': False, 'fp_plant_ids': [(6, 0, plant_a.ids)]})
        visible = self.env['fp.hold'].with_user(self.qa_user).search([('id', 'in', (hold_a | hold_b).ids)])
        self.assertEqual(visible, hold_a)

    def test_roles_and_rights(self):
        with self.assertRaises(AccessError):
            self.env['fp.allergen'].with_user(self.pm_user).create({'name': 'X', 'code': 'x'})
        self.env['fp.allergen'].with_user(self.qa_user).create({'name': 'X', 'code': 'x'})
        with self.assertRaises(AccessError):
            self.env['fp.audit.log'].with_user(self.qc_user).search([])
        self.assertTrue(self.env['fp.audit.log'].with_user(self.qa_user).search([], limit=1) is not None)

    def test_config_pack_is_rerunnable(self):
        pack = self.env['fp.config.pack'].create({})
        pack.action_apply()
        self.assertIn('Blocked', pack.report)
        self.env['fp.config.pack'].create({}).action_apply()
        self.assertEqual(self.env['stock.location'].search_count(
            [('fp_is_blocked', '=', True), ('company_id', '=', self.company.id)]), 1)

    def test_default_food_category_uses_fefo(self):
        category = self.env.ref('fp_base.product_category_food')
        self.assertEqual(category.removal_strategy_id, self.env.ref('product_expiry.removal_fefo'))
