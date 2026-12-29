# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from psycopg2 import IntegrityError

from odoo.exceptions import ValidationError
from odoo.tests import tagged
from odoo.tools import mute_logger

from .common import FpSafetyCommon


@tagged('post_install', '-at_install')
class TestSafetyMasters(FpSafetyCommon):

    def test_hazard_library_seeded(self):
        types = set(self.env['fp.hazard'].search([]).mapped('hazard_type'))
        self.assertLessEqual({'biological', 'chemical', 'physical', 'allergen'}, types)

    def test_hazard_code_unique(self):
        with self.assertRaises(IntegrityError), mute_logger('odoo.sql_db'):
            self.env['fp.hazard'].create({'name': 'Duplicate', 'code': 'salmonella'})

    def test_ccp_limit_is_stored_in_celsius_and_shown_in_company_unit(self):
        self.assertEqual(self.ccp.min_limit, 75.0)
        self.assertEqual(self.ccp.limit_text, "\N{GREATER-THAN OR EQUAL TO} 75.00 \N{DEGREE SIGN}C")
        self.company.fp_temperature_unit = 'f'
        self.ccp.invalidate_recordset()
        self.assertAlmostEqual(self.ccp.min_limit_display, 167.0, places=6)
        self.assertEqual(self.ccp.limit_unit_label, "\N{DEGREE SIGN}F")
        # editing in the company unit stores Celsius
        self.ccp.min_limit_display = 176.0
        self.assertAlmostEqual(self.ccp.min_limit, 80.0, places=6)

    def test_ccp_weight_limit_converts(self):
        weight = self.env.ref('fp_base.qc_net_weight')
        ccp = self.env['fp.ccp'].create({
            'name': 'Net weight', 'code': 'net_w', 'parameter_id': weight.id,
            'limit_type': 'min', 'min_limit': 1.0,
        })
        self.company.fp_unit_system = 'imperial'
        ccp.invalidate_recordset()
        self.assertAlmostEqual(ccp.min_limit_display, 1.0 / 0.45359237, delta=0.005)

    def test_ccp_range_validation(self):
        with self.assertRaises(ValidationError):
            self.env['fp.ccp'].create({
                'name': 'Bad', 'code': 'bad', 'parameter_id': self.temperature.id,
                'limit_type': 'range', 'min_limit': 10, 'max_limit': 5,
            })

    def test_limit_check(self):
        self.assertTrue(self.ccp.fp_limit_ok(75.0))
        self.assertTrue(self.ccp.fp_limit_ok(90.0))
        self.assertFalse(self.ccp.fp_limit_ok(74.9))
        cold = self.env.ref('fp_safety.ccp_cold_holding')
        self.assertTrue(cold.fp_limit_ok(5.0))
        self.assertFalse(cold.fp_limit_ok(5.1))

    def test_master_change_is_audited(self):
        self.ccp.with_context(fp_reason='Review').min_limit = 76.0
        log = self.env['fp.audit.log'].search([('res_model', '=', 'fp.ccp'), ('res_id', '=', self.ccp.id)])
        self.assertTrue(log)


@tagged('post_install', '-at_install')
class TestProductionLine(FpSafetyCommon):

    def test_line_code_uniqueness_and_plant_rules(self):
        plant = self.env['stock.warehouse'].search([('company_id', '=', self.env.company.id)], limit=1)
        line = self._make_line('Line 1', area='Mixing', plant=plant)
        self.assertEqual(line._name, 'mrp.workcenter', "production lines are Odoo work centers")
        self.assertEqual((line.area_id.name, line.plant_id), ('Mixing', plant))
        self.assertEqual(line.area_id.code, ('%s/MIXING' % plant.code).upper())
        with self.assertRaises(ValidationError):
            self.env['mrp.workcenter'].create({
                'name': ' line 1 ', 'area_id': line.area_id.id, 'plant_id': plant.id})
        other_plant = self.env['stock.warehouse'].create({'name': 'Other plant', 'code': 'OPL'})
        with self.assertRaises(ValidationError):  # the area belongs to another plant
            self.env['mrp.workcenter'].create({
                'name': 'Line 9', 'area_id': line.area_id.id, 'plant_id': other_plant.id})
        plan = self._make_plan()
        plan.write({'plant_id': plant.id, 'line_id': line.id})
        with self.assertRaises(ValidationError):  # plan and line must share a plant
            plan.plant_id = other_plant
        with self.assertRaises(ValidationError):  # the area cannot leave a plant that has lines
            line.area_id.plant_id = other_plant
