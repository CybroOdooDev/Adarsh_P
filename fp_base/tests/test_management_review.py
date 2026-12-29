# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from datetime import date, timedelta

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import Form, new_test_user, tagged
from odoo.tools.safe_eval import safe_eval

from .common import FpCommon


@tagged('post_install', '-at_install')
class TestManagementReview(FpCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.manager = new_test_user(cls.env, 'fp_mr_manager', groups='fp_base.group_fp_manager')
        cls.qa_manager = new_test_user(cls.env, 'fp_mr_qa', groups='fp_base.group_fp_qa_manager')
        cls.owner = new_test_user(cls.env, 'fp_mr_owner', groups='fp_base.group_fp_user')
        cls.other = new_test_user(cls.env, 'fp_mr_other', groups='fp_base.group_fp_user')
        (cls.manager | cls.qa_manager | cls.owner | cls.other).fp_all_plants = True
        cls.today = fields.Date.context_today(cls.env['fp.management.review'])
        cls.partner = cls.env['res.partner'].create({'name': 'Retailer'})

    def _complaint(self, day, **values):
        return self.env['fp.complaint'].create({
            'partner_id': self.partner.id, 'description': 'Leaking pack', 'received_date': day, **values})

    def _review(self, **values):
        return self.env['fp.management.review'].with_user(self.qa_manager).create({
            'date_from': date(2001, 7, 1), 'date_to': date(2001, 12, 31), **values})

    def _closed(self, **values):
        review = self._review(conclusion='Effective', action_ids=[(0, 0, {
            'name': 'Replace the sealer', 'responsible_id': self.owner.id,
            'due_date': self.today + timedelta(days=30)})], **values)
        review.action_start()
        review.action_close()
        return review

    def _input(self, review, code):
        return review.input_ids.filtered(lambda line: line.code == code)

    def test_figures_of_the_period(self):
        for day in (date(2001, 7, 1), date(2001, 12, 31), date(2001, 6, 30), date(2002, 1, 1)):
            self._complaint(day)
        review = self._review()
        self.assertTrue(review.name.startswith('MR/'))
        self.assertFalse(review.input_ids)
        review.action_start()
        line = self._input(review, 'complaint')
        self.assertEqual(line.count, 2)
        self.assertEqual(
            self.env['fp.complaint'].search_count(line.action_view_records()['domain']), 2)

        line.comment = 'Sealer worn'
        self._complaint(date(2001, 8, 1))
        review.action_refresh_inputs()
        self.assertEqual(self._input(review, 'complaint'), line)
        self.assertEqual((line.count, line.comment), (3, 'Sealer worn'))

    def test_closed_and_not_closed_make_the_total(self):
        def close(complaint):
            complaint.ncr_id.action_close('Done')
            complaint.action_close('Done')
        close(self._complaint(date(2001, 8, 1)))
        self._complaint(date(2001, 9, 1)).action_investigate()
        self._complaint(date(2001, 10, 1))
        close(self._complaint(date(2001, 3, 1)))  # not in the period
        self._complaint(date(2002, 1, 1))         # not in the period
        review = self._review()
        review.action_start()
        line = self._input(review, 'complaint')
        self.assertEqual((line.closed_count, line.open_count, line.count), (1, 2, 3))
        for line in review.input_ids:
            self.assertEqual(line.closed_count + line.open_count, line.count, line.name)

    def test_calibrations_and_licences(self):
        scale = self.env['maintenance.equipment'].create({'name': 'Scale', 'fp_calibration_required': True})
        for day, result in ((date(2001, 8, 1), 'fail'), (date(2001, 9, 1), 'pass'), (date(2000, 9, 1), 'pass')):
            self.env['fp.calibration'].create({'equipment_id': scale.id, 'calibration_date': day, 'result': result})
        items = self.env['fp.compliance.item'].create([
            {'name': name, 'expiry_date': date(2001, 8, 1)} for name in ('Renewed', 'Expired', 'Cancelled')])
        self.env['fp.compliance.item'].create({
            'name': 'Renewed', 'previous_id': items[0].id, 'expiry_date': date(2030, 1, 1)})
        items[2].action_cancel()
        review = self._review()
        review.action_start()
        for code in ('calibration', 'compliance'):
            line = self._input(review, code)
            self.assertEqual((line.closed_count, line.open_count, line.count), (1, 1, 2), code)

    def test_period_uses_the_timezone_of_the_user(self):
        review = self._review().with_context(tz='Asia/Kolkata')
        domain = review._fp_input_domain({'model': 'fp.ncr', 'domain': [], 'date_field': 'create_date'})
        self.assertIn('2001-06-30 18:30:00', [str(leaf[2]) for leaf in domain if leaf != '!'])

    def test_every_figure_opens_its_records(self):
        plant = self.env.ref('stock.warehouse0')
        for review in (self._review(), self._review(plant_id=plant.id)):
            review.action_start()
            self.assertEqual(len(review.input_ids), len(review._fp_input_definitions()))
            for line in review.input_ids:
                action = line.action_view_records()
                self.assertEqual(self.env[action['res_model']].sudo().search_count(action['domain']), line.count)

    def test_plant_figures(self):
        plant = self.env.ref('stock.warehouse0')
        self._complaint(date(2001, 8, 1), plant_id=plant.id)
        self._complaint(date(2001, 8, 1))
        review = self._review(plant_id=plant.id)
        review.action_start()
        self.assertEqual(self._input(review, 'complaint').count, 1)
        self.assertNotIn('whole company', self._input(review, 'complaint').name)
        self.assertIn('whole company', self._input(review, 'capa').name)

    def test_close(self):
        review = self._review()
        with self.assertRaises(UserError):
            review.action_close()
        review.action_start()
        with self.assertRaises(UserError):
            review.action_close()
        review.write({'conclusion': 'Effective', 'next_review_date': self.today + timedelta(days=180)})
        with self.assertRaises(UserError):
            review.with_user(self.manager).action_close()
        review.action_close()
        self.assertEqual((review.state, review.closed_by_id), ('closed', self.qa_manager))
        self.assertEqual(review.activity_ids.date_deadline, review.next_review_date)
        for change in (lambda: review.write({'conclusion': 'Other'}),
                       lambda: review.input_ids[0].write({'comment': 'Late'}),
                       lambda: review.write({'action_ids': [(0, 0, {
                           'name': 'Late', 'responsible_id': self.owner.id, 'due_date': self.today})]}),
                       review.action_refresh_inputs, review.action_cancel, review.unlink):
            with self.assertRaises(UserError):
                change()
        log = self.env['fp.audit.log'].search([
            ('res_model', '=', 'fp.management.review'), ('res_id', '=', review.id), ('kind', '=', 'transition')])
        self.assertEqual(len(log), 2)

    def test_action_followed_up_by_its_owner(self):
        action = self._closed().action_ids
        self.assertEqual(action.activity_ids.user_id, self.owner)
        with self.assertRaises(AccessError):
            action.with_user(self.other).write({'result': 'Not mine'})
        mine = action.with_user(self.owner)
        with self.assertRaises(UserError):
            mine.due_date = self.today + timedelta(days=90)
        with self.assertRaises(UserError):
            mine.action_done()
        mine.result = 'New sealer installed'
        mine.action_done()
        self.assertEqual((action.state, action.done_date), ('done', self.today))
        self.assertFalse(action.activity_ids)
        action.with_user(self.manager).action_reopen()
        self.assertEqual(action.activity_ids.user_id, self.owner)
        action.with_user(self.manager).responsible_id = self.other
        self.assertEqual(action.activity_ids.user_id, self.other)

    def test_action_overdue(self):
        action = self._closed().action_ids
        self.assertFalse(action.is_overdue)
        action.due_date = self.today - timedelta(days=1)
        self.assertTrue(action.is_overdue)
        self.assertIn(action, self.env['fp.management.review.action'].search([('is_overdue', '=', True)]))
        self.assertNotIn(action, self.env['fp.management.review.action'].search([('is_overdue', '=', False)]))

    def test_capa_from_action(self):
        review = self._closed()
        action = review.action_ids
        self.assertEqual(review.capa_count, 0)
        action.with_user(self.manager).action_create_capa()
        self.assertEqual(review.capa_count, 1)
        self.assertEqual(self.env['fp.capa'].search(review.action_view_capa()['domain']), action.capa_id)
        self.assertEqual(action.capa_id.source, 'management_review')
        self.assertEqual(action.capa_id.responsible_id, self.owner)
        with self.assertRaises(UserError):
            action.action_create_capa()
        action.result = 'Done'
        with self.assertRaises(UserError):
            action.action_done()
        action.capa_id.effectiveness_check = 'No leaks'
        action.capa_id.action_close()
        action.action_done()
        self.assertEqual(action.state, 'done')

    def test_pending_actions_of_earlier_reviews(self):
        first = self._closed()
        plant_review = self._review(plant_id=self.env.ref('stock.warehouse0').id)
        second = self._review()
        (second | plant_review).action_start()
        self.assertEqual(second.previous_action_ids, first.action_ids)
        self.assertFalse(plant_review.previous_action_ids)
        first.action_ids.result = 'Replaced'
        first.action_ids.action_done()
        second.action_refresh_inputs()
        self.assertFalse(second.previous_action_ids)

    def test_dates_and_rights(self):
        with self.assertRaises(ValidationError):
            self._review(date_to=date(2001, 1, 1))
        with self.assertRaises(ValidationError):
            self._review(next_review_date=self.today)
        with self.assertRaises(AccessError):
            self.env['fp.management.review'].with_user(self.owner).create({})
        review = self._review()
        review.action_start()
        with self.assertRaises(UserError):
            review.date_from = date(2001, 1, 1)
        review.action_cancel()
        review.unlink()
        self.assertFalse(review.exists())

    def test_chairperson_is_not_an_attendee(self):
        """Also for a manager without rights on Employees."""
        chair, other, no_login = self.env['hr.employee'].create([
            {'name': 'MR Chair', 'user_id': self.qa_manager.id}, {'name': 'MR Other', 'user_id': self.owner.id},
            {'name': 'MR Operator'}])
        self.env.flush_all()
        chair, other, no_login = (
            self.env['hr.employee.public'].browse(employee.id) for employee in (chair, other, no_login))
        Review = self.env['fp.management.review'].with_user(self.manager)
        self.assertFalse(self.manager.has_group('hr.group_hr_user'))
        domain = safe_eval(Review._fields['attendee_ids'].domain, {'chairperson_id': self.qa_manager.id})
        found = self.env['hr.employee.public'].with_user(self.manager).name_search('MR ', domain)
        self.assertEqual({row[0] for row in found}, {other.id, no_login.id})
        form = Form(Review)
        for employee in (chair, other, no_login):
            form.attendee_ids.add(employee)
        form.chairperson_id = self.qa_manager
        review = form.save()
        self.assertEqual(review.attendee_ids, other | no_login)
        review.invalidate_recordset()
        shown = review.web_read({'attendee_ids': {'fields': {'display_name': {}}}})[0]['attendee_ids']
        self.assertEqual({row['display_name'] for row in shown}, {'MR Other', 'MR Operator'})

    def test_form(self):
        form = Form(self.env['fp.management.review'].with_user(self.manager))
        with form.action_ids.new() as line:
            line.name = 'Hire a QC analyst'
            line.responsible_id = self.owner
            line.due_date = self.today
        review = form.save()
        self.assertEqual(review.date_from, self.today.replace(day=1))
        self.assertEqual((review.date_to + timedelta(days=1)).day, 1)
        self.assertEqual(review.date_to.month, self.today.month)
        review.action_start()
        with Form(review) as form, form.input_ids.edit(0) as line:
            line.comment = 'Fine'
        self.assertEqual(review.input_ids[0].comment, 'Fine')
