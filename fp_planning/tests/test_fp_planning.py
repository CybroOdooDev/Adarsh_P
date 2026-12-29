# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

from odoo import fields
from odoo.tests.common import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestFpPlanning(TransactionCase):
    """Unit tests for Workforce Planning: roles, contract/temp labour, shifts,
    line crew, labour time & batch cost sync, training, and dashboard."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.today = fields.Date.context_today(cls.env['fp.shift.roster'])

        cls.shift = cls.env['fp.work.shift'].create({
            'name': 'Test Morning Shift',
            'start_time': 6.0,
            'end_time': 14.0,
            'company_id': cls.company.id,
        })
        cls.workcenter = cls.env['mrp.workcenter'].create({
            'name': 'Test Mixing Line',
            'code': 'TST_L1',
            'company_id': cls.company.id,
        })
        cls.role = cls.env['fp.plant.role'].create({
            'name': 'Test Mixer Operator',
            'code': 'TST_MIX',
            'hourly_rate': 20.0,
            'company_id': cls.company.id,
        })
        cls.perm_type = cls.env['hr.contract.type'].create({
            'name': 'Test Permanent',
            'fp_is_temporary': False,
        })
        cls.temp_type = cls.env['hr.contract.type'].create({
            'name': 'Test Temporary',
            'fp_is_temporary': True,
        })
        cls.agency = cls.env['res.partner'].create({
            'name': 'Test Staffing Agency',
            'is_company': True,
        })

        cls.emp_perm = cls.env['hr.employee'].create({
            'name': 'Test Permanent Worker',
            'company_id': cls.company.id,
            'contract_type_id': cls.perm_type.id,
            'fp_plant_role_id': cls.role.id,
            'fp_shift_id': cls.shift.id,
            'fp_production_line_id': cls.workcenter.id,
            'fp_floor_eligible': True,
            'fp_hourly_rate': 0.0,
        })
        cls.emp_temp = cls.env['hr.employee'].create({
            'name': 'Test Temporary Worker',
            'company_id': cls.company.id,
            'contract_type_id': cls.temp_type.id,
            'fp_plant_role_id': cls.role.id,
            'fp_shift_id': cls.shift.id,
            'fp_production_line_id': cls.workcenter.id,
            'fp_agency_id': cls.agency.id,
            'fp_floor_eligible': True,
            'fp_hourly_rate': 18.0,
            'contract_date_start': cls.today - timedelta(days=30),
            'contract_date_end': cls.today - timedelta(days=1),
        })

    def test_01_contract_and_temporary_labour(self):
        """Temporary flag, agency, and contract expiry warnings work on employees and shifts."""
        self.assertFalse(self.emp_perm.fp_is_temporary)
        self.assertTrue(self.emp_temp.fp_is_temporary)
        self.assertTrue(self.emp_temp._fp_check_contract(self.today))

        roster = self.env['fp.shift.roster'].create({
            'employee_id': self.emp_temp.id,
            'date': self.today,
            'shift_id': self.shift.id,
            'role_id': self.role.id,
            'company_id': self.company.id,
        })
        self.assertTrue(roster.is_temporary)
        self.assertEqual(roster.agency_id, self.agency)
        self.assertTrue(roster.contract_warning)

        # Updating contract end date to future clears the warning
        self.emp_temp.contract_date_end = self.today + timedelta(days=30)
        roster.invalidate_recordset(['contract_warning'])
        self.assertFalse(roster.contract_warning)

    def test_02_add_shift_wizard_skips_expired(self):
        """Add Shifts wizard creates shifts and skips expired contracts in bulk mode."""
        wiz = self.env['fp.add.shift.wizard'].create({
            'assign_to': 'all',
            'date_from': self.today,
            'date_to': self.today,
            'shift_id': self.shift.id,
            'role_id': self.role.id,
            'line_id': self.workcenter.id,
            'company_id': self.company.id,
        })
        wiz.action_create_shifts()
        rosters = self.env['fp.shift.roster'].search([
            ('date', '=', self.today),
            ('shift_id', '=', self.shift.id),
        ])
        self.assertIn(self.emp_perm, rosters.employee_id)
        self.assertNotIn(self.emp_temp, rosters.employee_id)

    def test_03_labour_time_rate_cost_and_batch_sync(self):
        """Labour time resolves employee/role rates, runs timers, and syncs fp.cost.line."""
        product = self.env['product.product'].create({
            'name': 'Test Finished Food',
            'type': 'consu',
            'is_storable': True,
            'tracking': 'lot',
        })
        lot = self.env['stock.lot'].create({
            'name': 'TST-BATCH-001',
            'product_id': product.id,
            'company_id': self.company.id,
        })
        mo = self.env['mrp.production'].create({
            'product_id': product.id,
            'product_qty': 10.0,
            'fp_work_shift_id': self.shift.id,
            'lot_producing_ids': [(4, lot.id)],
            'company_id': self.company.id,
        })

        # Permanent worker has fp_hourly_rate=0 -> falls back to role.hourly_rate (20.0)
        lt_perm = self.env['fp.labour.time'].create({
            'date': self.today,
            'shift_id': self.shift.id,
            'line_id': self.workcenter.id,
            'order_id': mo.id,
            'employee_id': self.emp_perm.id,
            'role_id': self.role.id,
            'hours': 2.0,
            'company_id': self.company.id,
        })
        self.assertEqual(lt_perm.hourly_rate, 20.0)
        self.assertEqual(lt_perm.cost, 40.0)
        self.assertTrue(lt_perm.cost_line_id)
        self.assertEqual(lt_perm.cost_line_id.amount, 40.0)

        # Temporary worker has fp_hourly_rate=18.0 -> overrides role rate
        lt_temp = self.env['fp.labour.time'].create({
            'date': self.today,
            'shift_id': self.shift.id,
            'line_id': self.workcenter.id,
            'order_id': mo.id,
            'employee_id': self.emp_temp.id,
            'role_id': self.role.id,
            'hours': 1.5,
            'company_id': self.company.id,
        })
        self.assertEqual(lt_temp.hourly_rate, 18.0)
        self.assertEqual(lt_temp.cost, 27.0)
        self.assertTrue(lt_temp.is_temporary)
        self.assertEqual(mo.fp_labour_cost, 67.0)

        # Timer start and pause creates a log entry
        lt_perm.action_start_timer()
        self.assertTrue(lt_perm.is_timer_running)
        lt_perm.action_pause_timer()
        self.assertFalse(lt_perm.is_timer_running)
        self.assertTrue(lt_perm.log_ids)

    def test_04_training_and_dashboard(self):
        """Training sessions complete cleanly and dashboard returns structured data."""
        plan = self.env['fp.training.plan'].create({
            'name': 'Test GMP Training',
            'company_id': self.company.id,
        })
        session = self.env['fp.training.session'].create({
            'name': 'Test GMP Session 1',
            'plan_id': plan.id,
            'date': self.today,
            'duration': 2.0,
            'company_id': self.company.id,
            'attendee_ids': [(0, 0, {
                'employee_id': self.emp_perm.id,
                'attendance': 'attended',
                'completed': True,
            })],
        })
        session.action_schedule()
        self.assertEqual(session.state, 'scheduled')
        session.action_done()
        self.assertEqual(session.state, 'done')

        data = self.env['fp.workforce.dashboard'].get_data('today', self.shift.id)
        self.assertIn('parts', data)
        self.assertIn('gauges', data)