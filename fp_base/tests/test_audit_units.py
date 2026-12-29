# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import FpCommon


@tagged('post_install', '-at_install')
class TestAuditAndUnits(FpCommon):

    def test_master_change_is_logged_and_log_is_append_only(self):
        allergen = self.env.ref('fp_base.allergen_milk')
        allergen.with_context(fp_reason='Rename').name = 'Dairy milk'
        log = self.env['fp.audit.log'].search([('res_model', '=', 'fp.allergen'), ('res_id', '=', allergen.id)])
        self.assertEqual(len(log), 1)
        self.assertEqual(log.field_name, 'name')
        self.assertEqual(log.model_label, self.env['ir.model']._get('fp.allergen').name)
        self.assertEqual(log.field_label, self.env['fp.allergen']._fields['name'].string)
        self.assertEqual(log.display_name, log.model_label)
        self.assertEqual(log.old_value, 'Milk')
        self.assertEqual(log.new_value, 'Dairy milk')
        self.assertEqual(log.user_id, self.env.user)
        with self.assertRaises(UserError):
            log.write({'new_value': 'x'})
        with self.assertRaises(UserError):
            log.unlink()

    def test_product_food_field_change_is_logged(self):
        self.product.product_tmpl_id.fp_is_ingredient = True
        log = self.env['fp.audit.log'].search([
            ('res_model', '=', 'product.template'), ('field_name', '=', 'fp_is_ingredient')])
        self.assertTrue(log)

    def test_units_round_trip(self):
        unit = self.env['fp.unit']
        self.company.write({'fp_unit_system': 'imperial', 'fp_temperature_unit': 'f'})
        for value in (-18.0, 0.0, 72.0, 135.5):
            shown = unit.temperature_to_display(value)
            self.assertAlmostEqual(unit.temperature_from_display(shown), value, places=9)
        self.assertAlmostEqual(unit.temperature_to_display(72.0), 161.6, places=6)
        for value in (0.25, 1.0, 1000.0):
            self.assertAlmostEqual(unit.weight_from_display(unit.weight_to_display(value)), value, places=9)
        self.company.write({'fp_unit_system': 'metric', 'fp_temperature_unit': 'c'})
        self.assertEqual(unit.temperature_to_display(72.0), 72.0)

    def test_regulatory_profile_selects_allergen_set(self):
        eu = self.env.ref('fp_base.profile_eu')
        us = self.env.ref('fp_base.profile_us')
        self.assertEqual(len(eu.allergen_set_id.allergen_ids), 14)
        self.assertEqual(len(us.allergen_set_id.allergen_ids), 9)
        self.company.fp_regulatory_profile_id = eu
        warehouse = self.env['stock.warehouse'].search([('company_id', '=', self.company.id)], limit=1)
        self.assertEqual(self.company._fp_get_profile(warehouse), eu)
        warehouse.fp_regulatory_profile_id = us
        self.assertEqual(self.company._fp_get_profile(warehouse), us)
