# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

from dateutil.relativedelta import relativedelta

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import Form, new_test_user, tagged

from .common import FpCommon


@tagged('post_install', '-at_install')
class TestAudit(FpCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.auditor = new_test_user(cls.env, 'fp_auditor', groups='fp_base.group_fp_auditor')
        cls.qa_manager = new_test_user(cls.env, 'fp_qa_mgr', groups='fp_base.group_fp_qa_manager')
        (cls.auditor | cls.qa_manager).fp_all_plants = True
        cls.today = fields.Date.context_today(cls.env['fp.audit'])
        cls.template = cls.env['fp.audit.template'].create({
            'name': 'GMP', 'audit_type': 'internal', 'line_ids': [
                (0, 0, {'name': 'Hands washed?', 'severity': 'minor'}),
                (0, 0, {'name': 'Metal detector verified?', 'severity': 'major'}),
                (0, 0, {'name': 'Floors clean?'}),
                (0, 0, {'name': 'Glass register?'})]})

    def _started(self):
        audit = self.env['fp.audit'].with_user(self.auditor).create({'template_id': self.template.id})
        audit.action_start()
        return audit

    def _completed(self):
        audit = self._started()
        for line, answer in zip(audit.line_ids, ('nonconform', 'nonconform', 'conform', 'na')):
            line.write({'answer': answer, 'evidence': 'Seen on line 1'})
        audit.result = 'conditional'
        audit.action_complete()
        return audit

    def test_full_flow(self):
        audit = self._completed()
        self.assertTrue(audit.name.startswith('AUD/'))
        self.assertEqual(audit.state, 'completed')
        self.assertAlmostEqual(audit.score, 100 / 3, places=1)
        minor, major = audit.finding_ids.sorted('id')
        self.assertFalse(minor.ncr_id)
        self.assertEqual(major.ncr_id.severity, 'major')
        self.assertEqual(major.ncr_id.source_res_id, audit.id)

        manager_audit = audit.with_user(self.qa_manager)
        with self.assertRaises(UserError):
            manager_audit.action_close()
        with self.assertRaises(UserError):
            minor.action_resolve()
        minor.correction = 'Staff retrained'
        minor.action_resolve()
        self.assertEqual(minor.state, 'closed')

        capa = major.capa_id
        self.assertTrue(capa, "The CAPA is raised with the NCR.")
        major.with_user(self.qa_manager).action_create_capa()
        self.assertEqual(major.capa_id, capa, "No second CAPA.")
        self.assertFalse(minor.capa_id)
        self.assertFalse(major.ncr_id.hold_id)
        self.assertEqual((capa.source, capa.ncr_id), ('audit', major.ncr_id))
        self.assertEqual(audit.capa_count, 1)
        capa.with_user(self.qa_manager).effectiveness_check = 'Verified'
        capa.with_user(self.qa_manager).action_close()
        self.assertEqual(major.state, 'open', "The NCR is still open.")
        major.ncr_id.with_user(self.qa_manager).action_close('Fixed')
        self.assertEqual(major.state, 'closed')
        with self.assertRaises(UserError):
            audit.action_close()
        manager_audit.action_close()
        self.assertEqual(audit.state, 'closed')
        self.assertEqual((audit.finding_count, audit.open_finding_count), (2, 0), "Solved findings are still counted.")

    def test_hold_reason_decides_ncr_and_capa(self):
        reason = self.env.ref('fp_base.hold_reason_audit_finding')
        self.assertTrue(reason.creates_ncr and reason.creates_capa)
        reason.creates_capa = False
        findings = self._completed().finding_ids
        major = findings.filtered(lambda f: f.severity == 'major')
        self.assertTrue(major.ncr_id)
        self.assertFalse(major.capa_id)
        self.assertEqual(findings.mapped('can_create_capa'), [True, True], "By hand when it is not automatic.")
        reason.creates_capa = True
        findings.invalidate_recordset()
        self.assertEqual(findings.filtered('can_create_capa'), major, "Only a major finding left without a CAPA.")
        self.assertFalse(any(self._completed().finding_ids.mapped('can_create_capa')), "Automatic: no button.")
        reason.creates_ncr = False
        major = self._completed().finding_ids.filtered(lambda f: f.severity == 'major')
        self.assertFalse(major.ncr_id or major.capa_id)
        major.correction = 'Record completed'
        major.action_resolve()
        self.assertEqual(major.state, 'closed', "Without an NCR the finding is resolved by hand.")

    def test_checklist_shown_while_planned(self):
        other = self.env['fp.audit.template'].create({'name': 'Short', 'line_ids': [(0, 0, {'name': 'Only one?'})]})
        form = Form(self.env['fp.audit'].with_user(self.auditor))
        form.template_id = other
        self.assertEqual(len(form.line_ids), 1)
        form.template_id = self.template
        self.assertEqual(len(form.line_ids), 4, "The questions of the first checklist are replaced.")
        audit = form.save()
        self.assertEqual((audit.state, len(audit.line_ids)), ('planned', 4))
        audit.action_start()
        self.assertEqual(len(audit.line_ids), 4, "Starting does not copy the questions again.")
        self.assertEqual(len(self.env['fp.audit'].create({'template_id': self.template.id}).line_ids), 4)

    def test_result_follows_answers(self):
        audit = self._started()
        with Form(audit) as form:
            for index in range(4):
                self.assertFalse(form.result, "No result while a question is unanswered.")
                with form.line_ids.edit(index) as line:
                    line.answer = 'conform'
            self.assertEqual(form.result, 'pass')
            with form.line_ids.edit(1) as line:
                line.answer = 'nonconform'
                line.evidence = 'No record'
            self.assertEqual(form.result, 'conditional')
        self.assertEqual(audit.result, 'conditional')
        with self.assertRaises(AssertionError), Form(audit) as form:
            form.result = 'fail'  # read-only
        audit.line_ids.answer = 'na'
        self.assertEqual(audit.result, 'fail', "Also follows changes made outside the form.")
        audit.result = 'pass'
        audit.action_complete()
        self.assertEqual(audit.result, 'fail', "Completing always uses the answers.")
        audit.sudo().action_close()
        self.assertEqual(audit.result, 'fail')

    def test_result_without_checklist(self):
        audit = self.env['fp.audit'].create({})
        audit.action_start()
        with self.assertRaises(UserError):
            audit.action_complete()
        with Form(audit) as form:
            form.result = 'conditional'
        audit.action_complete()
        self.assertEqual(audit.result, 'conditional')

    def test_result_by_answers(self):
        """One kind of answer gives Pass or Fail, any mix a Conditional pass, whatever the severity."""
        for answers, expected in (
            (('conform',) * 4, 'pass'),
            (('na',) * 4, 'fail'),
            (('nonconform',) * 4, 'fail'),
            (('conform', 'na', 'na', 'na'), 'conditional'),
            (('conform', 'nonconform', 'conform', 'conform'), 'conditional'),
            (('nonconform', 'na', 'na', 'na'), 'conditional'),
            (('conform', 'nonconform', 'na', 'na'), 'conditional'),
        ):
            for severity in ('observation', 'critical'):
                with self.subTest(answers=answers, severity=severity):
                    audit = self._started()
                    audit.line_ids.write({'severity': severity, 'evidence': 'x'})
                    with Form(audit) as form:
                        for index, answer in enumerate(answers):
                            self.assertFalse(form.result, "No result while a question is unanswered.")
                            with form.line_ids.edit(index) as line:
                                line.answer = answer
                        self.assertEqual(form.result, expected)
                    audit.action_complete()
                    self.assertEqual(audit.result, expected)

    def test_result_by_findings(self):
        """A finding recorded by hand lowers the result of a conforming audit."""
        audit = self._started()
        audit.line_ids.answer = 'conform'
        self.assertEqual(audit._fp_suggested_result(), 'pass')
        finding = self.env['fp.audit.finding'].create({
            'audit_id': audit.id, 'name': 'Seen on the way', 'severity': 'observation'})
        self.assertEqual(audit._fp_suggested_result(), 'pass')
        finding.severity = 'major'
        self.assertEqual(audit._fp_suggested_result(), 'conditional')

    def test_completion_requirements(self):
        audit = self._started()
        self.assertEqual(len(audit.line_ids), 4)
        audit.result = 'pass'
        with self.assertRaises(UserError):
            audit.action_complete()
        audit.line_ids.answer = 'conform'
        audit.line_ids[0].answer = 'nonconform'
        with self.assertRaises(UserError):
            audit.action_complete()
        audit.line_ids[0].evidence = 'No soap'
        audit.action_create_findings()
        audit.action_complete()
        self.assertEqual(len(audit.finding_ids), 1, "Findings are not duplicated.")

    def test_completed_is_locked(self):
        audit = self._completed()
        for change in (
            lambda: audit.write({'result': 'pass'}),
            lambda: audit.line_ids[0].write({'answer': 'conform'}),
            lambda: audit.finding_ids[0].write({'severity': 'observation'}),
            lambda: audit.finding_ids[0].unlink(),
            lambda: audit.write({'finding_ids': [(0, 0, {'name': 'Late'})]}),
            lambda: audit.sudo().unlink(),
            audit.action_cancel,
        ):
            with self.assertRaises(UserError):
                change()

    def test_type_requirements(self):
        with self.assertRaises(ValidationError):
            self.env['fp.audit'].create({'audit_type': 'customer'})
        with self.assertRaises(ValidationError):
            self.env['fp.audit'].create({'audit_type': 'regulatory'})
        form = Form(self.env['fp.audit'].with_user(self.auditor))
        form.audit_type = 'regulatory'
        form.authority = 'FSSAI'
        self.assertEqual(form.save().state, 'planned')

    def test_programme_creates_audits(self):
        due = self.today + timedelta(days=10)
        programme = self.env['fp.audit.programme'].create({
            'name': 'GMP quarterly', 'template_id': self.template.id, 'next_date': due,
            'lead_auditor_id': self.auditor.id})
        later = self.env['fp.audit.programme'].create({
            'name': 'Later', 'next_date': self.today + timedelta(days=60)})
        cron = self.env['fp.audit.programme']._cron_fp_plan_audits
        cron()
        audit = programme.audit_ids
        self.assertEqual((len(audit), audit.planned_date), (1, due))
        self.assertEqual((audit.template_id, audit.lead_auditor_id), (self.template, self.auditor))
        self.assertEqual(programme.next_date, due + relativedelta(months=3))
        self.assertFalse(later.audit_ids)
        self.assertIn(self.qa_manager, audit.activity_ids.user_id)
        programme.next_date = self.today
        cron()
        self.assertEqual(len(programme.audit_ids), 1, "No second audit while one is open.")
        audit.action_cancel()
        cron()
        self.assertEqual(len(programme.audit_ids), 2)

    def test_overdue(self):
        late = self.env['fp.audit'].create({'planned_date': self.today - timedelta(days=1)})
        planned = self.env['fp.audit'].create({})
        found = self.env['fp.audit'].search([('is_overdue', '=', True)])
        self.assertIn(late, found)
        self.assertNotIn(planned, found)
        self.assertIn(planned, self.env['fp.audit'].search([('is_overdue', '=', False)]))
        self.env['fp.audit']._cron_fp_overdue_alerts()
        self.assertIn(self.qa_manager, late.activity_ids.user_id)

    def test_access(self):
        with self.assertRaises(AccessError):
            self.env['fp.audit'].with_user(self.qc_user).create({})
        with self.assertRaises(AccessError):
            self.env['fp.audit.programme'].with_user(self.auditor).create({'name': 'x'})
        plant = self.env['stock.warehouse'].search([('company_id', '=', self.company.id)], limit=1)
        hidden = self.env['fp.audit'].create({'plant_id': plant.id, 'line_ids': [(0, 0, {'name': 'q'})]})
        self.auditor.write({'fp_all_plants': False, 'fp_plant_ids': [(5,)]})
        self.assertNotIn(hidden, self.env['fp.audit'].with_user(self.auditor).search([]))
        self.assertFalse(self.env['fp.audit.line'].with_user(self.auditor).search([('audit_id', '=', hidden.id)]))

    def test_auditor_role(self):
        """An auditor carries out audits but cannot change the quality records; a QC Analyst can do both."""
        analyst = new_test_user(self.env, 'fp_analyst', groups='fp_base.group_fp_qc')
        for model in ('fp.quality.check', 'fp.quality.spec', 'fp.ncr', 'fp.capa', 'fp.audit.template'):
            records = self.env[model].with_user(self.auditor)
            self.assertTrue(records.has_access('read'), model)
            self.assertFalse(records.has_access('write'), model)
            self.assertFalse(records.has_access('create'), model)
        self.assertTrue(self.env['fp.quality.check'].with_user(analyst).has_access('write'))
        for user in (self.auditor, analyst):
            self.assertTrue(self.env['fp.audit'].with_user(user).has_access('create'))
        self.assertFalse(self.env['fp.audit'].with_user(self.auditor).has_access('unlink'))

    def test_settings_switch_hides_menus(self):
        menus = [self.env.ref('fp_base.%s' % xmlid).id for xmlid in (
            'menu_fp_audits', 'menu_fp_audit_findings', 'menu_fp_audit_programmes', 'menu_fp_audit_templates')]
        visible = self.env['ir.ui.menu'].with_user(self.auditor)._visible_menu_ids()
        self.assertTrue(set(menus) <= set(visible))
        self.env['res.config.settings'].create({'group_fp_audit': False}).execute()
        self.auditor.invalidate_recordset()
        visible = self.env['ir.ui.menu'].with_user(self.auditor)._visible_menu_ids()
        self.assertFalse(set(menus) & set(visible))
