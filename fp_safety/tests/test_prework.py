# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from datetime import date, datetime

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import tagged

from .common import FpSafetyCommon


@tagged('post_install', '-at_install')
class TestPrework(FpSafetyCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.user.tz = 'UTC'
        cls.env.company.partner_id.tz = 'UTC'
        cls.morning = cls.env.ref('fp_base.work_shift_morning')
        cls.night = cls.env.ref('fp_base.work_shift_night')
        cls.checklist = cls.env.ref('fp_safety.prework_checklist_hygiene')
        cls.plant = cls.env['stock.warehouse'].search([('company_id', '=', cls.env.company.id)], limit=1)
        cls.supervisor_user = cls.env['res.users'].create({
            'name': 'Line Supervisor', 'login': 'fp_line_sup', 'email': 'sup@example.com',
            'group_ids': [(6, 0, [cls.env.ref('fp_base.group_fp_user').id])],
        })
        cls.inspector = cls.env['res.users'].create({
            'name': 'Inspector', 'login': 'fp_inspector', 'email': 'insp@example.com',
            'group_ids': [(6, 0, [cls.env.ref('fp_safety.group_fp_prework_inspector').id])],
        })
        cls.supervisor = cls.env['hr.employee'].create({'name': 'Line Supervisor', 'user_id': cls.supervisor_user.id})
        cls.worker_user = cls.env['res.users'].create({
            'name': 'Packer', 'login': 'fp_packer', 'email': 'packer@example.com', 'tz': 'UTC',
            'group_ids': [(6, 0, [cls.env.ref('fp_base.group_fp_user').id])],
        })
        cls.worker = cls.env['hr.employee'].create({
            'name': 'Packer', 'user_id': cls.worker_user.id, 'parent_id': cls.supervisor.id,
            'fp_prework_required': True, 'fp_shift_id': cls.morning.id, 'fp_plant_id': cls.plant.id,
        })
        cls.worker2 = cls.env['hr.employee'].create({
            'name': 'Butcher', 'parent_id': cls.supervisor.id,
            'fp_prework_required': True, 'fp_shift_id': cls.morning.id, 'fp_plant_id': cls.plant.id,
        })

    def _check(self, employee=None, **vals):
        values = {'employee_id': (employee or self.worker).id, 'date': date(2026, 12, 17),
                  'shift_id': self.morning.id, 'plant_id': self.plant.id}
        values.update(vals)
        return self.env['fp.prework.check'].create(values)

    def test_checklist_lines_filled_and_cleared(self):
        check = self._check()
        self.assertEqual(check.checklist_id, self.checklist)
        self.assertEqual(len(check.line_ids), len(self.checklist.item_ids))
        check.line_ids.confirmed = True
        check.action_submit()
        self.assertEqual(check.state, 'cleared')
        self.assertFalse(check.activity_ids)
        with self.assertRaises(UserError):
            check.line_ids[0].confirmed = False
        with self.assertRaises(UserError):
            check.unlink()

    def test_critical_item_not_confirmed_alerts_supervisor(self):
        check = self._check()
        check.line_ids.filtered(lambda l: not l.critical).confirmed = False
        check.line_ids.filtered('critical').confirmed = True
        check.action_submit()
        self.assertEqual(check.state, 'cleared', "Non-critical items do not stop the worker.")
        check2 = self._check(employee=self.worker2)
        check2.line_ids.confirmed = True
        check2.line_ids.filtered('critical')[0].confirmed = False
        check2.action_submit()
        self.assertEqual(check2.state, 'not_cleared')
        self.assertIn(check2.line_ids.filtered('critical')[0].name, check2.failed_items)
        self.assertEqual(check2.activity_ids.user_id, self.supervisor_user)

    def test_one_check_per_worker_shift_day(self):
        self._check()
        with self.assertRaises(Exception), self.cr.savepoint():
            self._check()

    def test_cron_flags_missed_then_late_submit(self):
        self._check(employee=self.worker2).line_ids.confirmed = True
        # morning starts 06:00 UTC, grace 30 min
        self.assertFalse(self.env['fp.prework.check']._cron_flag_missed(now=datetime(2026, 12, 17, 6, 10)))
        missed = self.env['fp.prework.check']._cron_flag_missed(now=datetime(2026, 12, 17, 6, 45))
        self.assertEqual(missed.employee_id, self.worker)
        self.assertEqual(missed.state, 'missed')
        self.assertEqual(missed.activity_ids.user_id, self.supervisor_user)
        self.assertFalse(self.env['fp.prework.check']._cron_flag_missed(now=datetime(2026, 12, 17, 7, 0)),
                         "A shift is flagged once.")
        missed.line_ids.confirmed = True
        missed.action_submit()
        self.assertEqual(missed.state, 'cleared')
        self.assertTrue(missed.late)
        self.assertFalse(missed.activity_ids)

    def test_current_shift_handles_night(self):
        Shift = self.env['fp.work.shift']
        shift, day = Shift._fp_current(now=datetime(2026, 12, 17, 3, 0))
        self.assertEqual((shift, day), (self.night, date(2026, 12, 16)))
        shift, day = Shift._fp_current(now=datetime(2026, 12, 17, 9, 0))
        self.assertEqual((shift, day), (self.morning, date(2026, 12, 17)))

    def test_worker_opens_own_check(self):
        action = self.env['fp.prework.check'].with_user(self.worker_user).action_open_mine()
        check = self.env['fp.prework.check'].browse(action['res_id'])
        self.assertEqual(check.employee_id, self.worker)
        again = self.env['fp.prework.check'].with_user(self.worker_user).action_open_mine()
        self.assertEqual(again['res_id'], check.id)

    def test_inspection_verifies_and_escalates_warnings(self):
        good = self._check()
        good.line_ids.confirmed = True
        good.action_submit()
        missed = self._check(employee=self.worker2)
        missed.state = 'missed'
        inspection = self.env['fp.prework.inspection'].with_user(self.inspector).create({
            'check_date': date(2026, 12, 17), 'shift_id': self.morning.id, 'plant_id': self.plant.id})
        inspection.action_load_checks()
        self.assertEqual(inspection.line_ids.employee_id, self.worker | self.worker2)
        line_good = inspection.line_ids.filtered(lambda l: l.employee_id == self.worker)
        line_bad = inspection.line_ids - line_good
        self.assertEqual(line_good.finding, 'compliant')
        self.assertEqual(line_bad.finding, 'not_submitted')
        line_good.write({'finding': 'false_declaration', 'item_id': self.checklist.item_ids[2].id})
        self.assertEqual(inspection.compliance_rate, 0.0)
        inspection.action_complete()
        self.assertEqual(inspection.state, 'done')
        self.assertEqual(good.verification, 'false_declaration')
        self.assertEqual(good.verified_by, self.inspector)

        Action = self.env['fp.prework.action'].with_user(self.inspector)
        ctx = line_good.action_take_action()['context']
        first = Action.with_context(**ctx).create({})
        self.assertEqual(first.action_type, 'verbal')
        self.assertIn(self.checklist.item_ids[2].name, first.reason)
        self.assertEqual(line_good.action_id, first)
        first.action_issue()
        self.assertEqual(first.state, 'issued')
        second = Action.with_context(default_employee_id=self.worker.id).create({'reason': 'Again'})
        self.assertEqual(second.action_type, 'written')
        self.assertEqual(second.suggested_type, 'written')
        second.action_issue()
        third = Action.create({'employee_id': self.worker.id, 'reason': 'Third', 'action_type': 'retraining'})
        with self.assertRaises(UserError):
            third.action_issue()
        third.due_date = date(2026, 12, 31)
        third.action_issue()
        third.action_mark_completed()
        self.assertEqual(third.state, 'done')
        self.assertEqual(Action._fp_next_level(self.worker), 'final')
        with self.assertRaises(UserError):
            first.action_type = 'final'
        first.action_cancel()
        self.assertEqual(Action._fp_next_level(self.worker), 'final', "Highest level so far is written.")

    def test_action_opens_ncr(self):
        action = self.env['fp.prework.action'].with_user(self.inspector).create(
            {'employee_id': self.worker.id, 'reason': 'Jewellery in packing hall', 'action_type': 'note'})
        action.action_open_ncr()
        self.assertTrue(action.ncr_id)
        self.assertEqual(action.ncr_id.source_res_id, action.id)
        action.action_issue()
        self.assertEqual(action.state, 'done')

    def test_inspection_needs_inspector_role(self):
        manager = self.env['res.users'].create({
            'name': 'QA Manager', 'login': 'fp_qa_mgr_pw', 'email': 'qam@example.com',
            'group_ids': [(6, 0, [self.env.ref('fp_base.group_fp_manager').id])],
        })
        self.assertFalse(manager.has_group('fp_safety.group_fp_prework_inspector'))
        for user, visible in ((manager, False), (self.supervisor_user, False), (self.inspector, True),
                              (self.safety_user, True)):
            menus = self.env['ir.ui.menu'].with_user(user)._visible_menu_ids()
            for xmlid in ('fp_safety.menu_fp_prework_inspections', 'fp_safety.menu_fp_prework_actions'):
                self.assertEqual(self.env.ref(xmlid).id in menus, visible, (user.name, xmlid))
        with self.assertRaises(AccessError):
            self.env['fp.prework.inspection'].with_user(manager).create({'plant_id': self.plant.id})
        with self.assertRaises(AccessError):
            self.env['fp.prework.action'].with_user(manager).create(
                {'employee_id': self.worker.id, 'reason': 'x', 'action_type': 'note'})

    def test_critical_column_only_for_admins(self):
        menus = self.env['ir.ui.menu'].with_user(self.supervisor_user)._visible_menu_ids()
        self.assertNotIn(self.env.ref('fp_safety.menu_fp_prework_checklists_setup').id, menus)
        self.assertIn(self.env.ref('fp_safety.menu_fp_prework_checklists_setup').id,
                      self.env['ir.ui.menu'].with_user(self.safety_user)._visible_menu_ids())

    def test_access(self):
        with self.assertRaises(AccessError):
            self.env['fp.prework.inspection'].with_user(self.supervisor_user).create({'plant_id': self.plant.id})
        with self.assertRaises(AccessError):
            self.env['fp.prework.checklist'].with_user(self.supervisor_user).create({'name': 'x'})
        check = self._check().with_user(self.supervisor_user)
        check.line_ids.confirmed = True
        check.action_submit()
        self.assertEqual(check.submitted_by, self.supervisor_user)

    def test_reports_render(self):
        inspection = self.env['fp.prework.inspection'].create({'plant_id': self.plant.id})
        action = self.env['fp.prework.action'].create(
            {'employee_id': self.worker.id, 'reason': 'x', 'action_type': 'verbal'})
        for xmlid, rec in (('fp_safety.action_report_fp_prework_inspection', inspection),
                           ('fp_safety.action_report_fp_prework_action', action)):
            html = self.env['ir.actions.report']._render_qweb_html(xmlid, rec.ids)[0]
            self.assertTrue(html)

    def test_employee_workplace(self):
        """An employee's production area and line must belong to their plant and area."""
        plant = self.env['stock.warehouse'].search([('company_id', '=', self.env.company.id)], limit=1)
        line = self._make_line('Workplace line', area='Workplace area', plant=plant)
        other_area = self.env['fp.production.area'].create({'name': 'Other workplace area', 'plant_id': plant.id})
        employee = self.env['hr.employee'].create({'name': 'Line worker'})
        employee.write({'fp_plant_id': plant.id, 'fp_production_area_id': line.area_id.id,
                        'fp_production_line_id': line.id})
        self.assertEqual(employee.fp_production_line_id.area_id, employee.fp_production_area_id)
        with self.assertRaises(ValidationError):
            employee.fp_production_area_id = other_area
        # smart buttons on the area and the line
        self.assertEqual(line.fp_employee_count, 1)
        self.assertEqual(line.area_id.fp_employee_count, 1)
        action = line.action_fp_view_employees()
        self.assertEqual(action['context']['default_fp_production_line_id'], line.id)
        self.assertEqual(action['context']['default_fp_production_area_id'], line.area_id.id)
        new = self.env['hr.employee'].with_context(action['context']).create({'name': 'Added from the line'})
        self.assertEqual((new.fp_production_line_id, new.fp_production_area_id, new.fp_plant_id),
                         (line, line.area_id, line.plant_id))
        line.area_id.invalidate_recordset(['fp_employee_count'])
        self.assertEqual(line.area_id.fp_employee_count, 2)
        # add existing employees / remove them, from the smart button list
        old = self.env['hr.employee'].create({'name': 'Already here before'})
        ctx = line.action_fp_view_employees()['context']
        wizard_action = self.env['hr.employee'].with_context(ctx).action_fp_add_existing_employees()
        wizard = self.env['fp.workplace.assign'].with_context(wizard_action['context']).create(
            {'employee_ids': [(6, 0, old.ids)]})
        self.assertEqual(wizard.area_id, line.area_id)
        wizard.action_confirm()
        self.assertEqual((old.fp_production_line_id, old.fp_production_area_id, old.fp_plant_id),
                         (line, line.area_id, line.plant_id))
        old.with_context(ctx).action_fp_remove_from_workplace()
        self.assertFalse(old.fp_production_line_id)
        self.assertEqual(old.fp_production_area_id, line.area_id)

    def test_inspection_loads_only_its_area_or_line(self):
        """With a work center or area on the inspection, only the workers placed there are loaded,
        and an incident raised from it keeps the area and line."""
        line = self._make_line('Packing 1', area='Packing', plant=self.plant)
        other_line = self._make_line('Packing 2', area='Packing', plant=self.plant)
        self.worker.write({'fp_production_area_id': line.area_id.id, 'fp_production_line_id': line.id})
        self.worker2.write({'fp_production_area_id': other_line.area_id.id,
                            'fp_production_line_id': other_line.id})
        self._check()
        self._check(employee=self.worker2)
        Inspection = self.env['fp.prework.inspection'].with_user(self.inspector)
        base = {'check_date': date(2026, 12, 17), 'shift_id': self.morning.id, 'plant_id': self.plant.id}
        by_line = Inspection.create({**base, 'production_area_id': line.area_id.id, 'production_line_id': line.id})
        by_line.action_load_checks()
        self.assertEqual(by_line.line_ids.employee_id, self.worker)
        by_area = Inspection.create({**base, 'production_area_id': line.area_id.id})
        by_area.action_load_checks()
        self.assertEqual(by_area.line_ids.employee_id, self.worker | self.worker2)
        everyone = Inspection.create(base)
        everyone.action_load_checks()
        self.assertEqual(everyone.line_ids.employee_id, self.worker | self.worker2)
        with self.assertRaises(ValidationError):
            Inspection.create({**base, 'production_area_id': line.area_id.id,
                               'production_line_id': self._make_line('Mix 1', area='Mixing', plant=self.plant).id})
        values = by_line._fp_incident_values()
        self.assertEqual((values['production_area_id'], values['production_line_id']), (line.area_id.id, line.id))
