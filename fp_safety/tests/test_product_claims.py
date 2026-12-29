# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

from freezegun import freeze_time

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import Form, tagged

from .common import FpSafetyCommon


@tagged('post_install', '-at_install')
class TestProductClaims(FpSafetyCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.today = fields.Date.today()
        cls.env.company.fp_business_type = 'manufacturing'
        cls.juice = cls.env['product.template'].create({'name': 'Mango juice', 'fp_is_food': True})
        cls.drink = cls.env['product.template'].create({'name': 'Mango drink zero', 'fp_is_food': True})
        cls.organic = cls.env.ref('fp_base.mark_organic')
        cls.vegan = cls.env.ref('fp_base.mark_vegan')

    def _doc(self, user=None):
        return self.env['ir.attachment'].with_user(user or self.qc_user).create(
            {'name': 'lab_report.pdf', 'raw': b'%PDF-1.4 doc'})

    def _claim(self, mark=None, product=None, source='manufacturing', user=None, doc=True):
        mark = mark or self.organic
        product = product or self.juice
        product.fp_dietary_mark_ids = [(4, mark.id)]       # the mark is on the product's Food tab first
        vals = {'mark_id': mark.id, 'product_tmpl_id': product.id, 'source': source, 'claim_text': 'Certified'}
        if doc:
            vals.update(document_type='coa', document_ids=[(6, 0, self._doc(user).ids)])
        return self.env['fp.product.claim'].with_user(user or self.qc_user).create(vals)

    def _approved(self, **kwargs):
        claim = self._claim(**kwargs)
        claim.action_submit()
        claim.with_user(self.safety_user).action_approve()
        return claim

    # ------------------------------------------------------------------
    # Type, source and document
    # ------------------------------------------------------------------
    def test_type_is_a_mark_of_the_product(self):
        self.drink.fp_dietary_mark_ids = [(6, 0, self.vegan.ids)]
        form = Form(self.env['fp.product.claim'].with_user(self.qc_user))
        self.assertEqual(form.source, 'manufacturing', "proposed from the business type")
        form.product_tmpl_id = self.drink
        self.assertEqual(form.product_mark_ids[:], self.vegan)
        form.mark_id = self.vegan
        form.document_type = 'lab_report'
        form.document_ids.add(self._doc())
        claim = form.save()
        self.assertEqual(claim.display_name, f"{claim.name} Vegan – Mango drink zero")
        self.assertEqual(claim.support_state, 'supported')
        with self.assertRaisesRegex(UserError, 'does not carry the Organic mark'):
            self.env['fp.product.claim'].with_user(self.qc_user).create(
                {'mark_id': self.organic.id, 'product_tmpl_id': self.drink.id})
        for model in ('fp.claim.type', 'fp.certification.scheme'):
            self.assertNotIn(model, self.env)

    def test_distributor_proposes_supply(self):
        self.env.company.fp_business_type = 'distribution'
        self.assertEqual(self.env['fp.product.claim'].default_get(['source'])['source'], 'supply')

    def test_manufacturing_needs_the_document_and_its_type(self):
        claim = self._claim(doc=False)
        self.assertEqual(claim.support_state, 'unsupported')
        self.assertIn('Attach the supporting document', claim.support_issues)
        self.assertIn('Select the document type', claim.support_issues)
        with self.assertRaises(UserError):
            claim.action_submit()
        claim.document_ids = [(6, 0, self._doc().ids)]
        self.assertIn('Select the document type', claim.support_issues)
        claim.document_type = 'lab_report'
        self.assertEqual(claim.support_state, 'supported')
        claim.action_submit()
        self.assertEqual(claim.state, 'submitted')

    def test_supply_needs_the_document_and_a_finished_product(self):
        claim = self._claim(source='supply', doc=False)
        self.assertEqual(claim.support_state, 'unsupported')
        self.assertIn('Attach the supporting document', claim.support_issues)
        claim.write({'document_type': 'coa', 'document_ids': [(6, 0, self._doc().ids)]})
        self.assertEqual(claim.support_state, 'supported')
        sugar = self.env['product.template'].create({'name': 'Sugar', 'fp_is_food': True, 'fp_is_ingredient': True})
        with self.assertRaisesRegex(ValidationError, 'is an ingredient'), self.env.cr.savepoint():
            self._claim(mark=self.vegan, product=sugar, source='supply')
        self.assertTrue(self._claim(mark=self.vegan, product=sugar), "an ingredient can carry a manufacturing claim")
        self.assertIn('fp_is_ingredient', claim._fields['product_tmpl_id'].domain)

    def test_document_is_pdf_or_word(self):
        claim = self._claim(source='supply')
        for name in ('photo.png', 'sheet.xlsx'):
            image = self.env['ir.attachment'].with_user(self.qc_user).create({'name': name, 'raw': b'x'})
            with self.assertRaisesRegex(ValidationError, 'PDF or Word'), self.env.cr.savepoint():
                claim.write({'document_ids': [(4, image.id)]})
        word = self.env['ir.attachment'].with_user(self.qc_user).create({'name': 'licence.docx', 'raw': b'x'})
        claim.write({'document_ids': [(4, word.id)], 'document_type': 'licence'})
        self.assertEqual(len(claim.document_ids), 2)

    def test_no_supplier_connection(self):
        module = self.env['ir.module.module'].search([('name', '=', 'fp_safety')])
        self.assertNotIn('fp_procurement', module.dependencies_id.mapped('name'))
        self.assertFalse(self.env.ref('fp_safety.mail_template_supplier_certificate_expiry', raise_if_not_found=False))
        self.assertNotIn('supplier_certificate_ids', self.env['fp.product.claim']._fields)
        self.assertNotIn('fp_supplier_certificate_ids', self.env['product.template']._fields)

    # ------------------------------------------------------------------
    # Workflow
    # ------------------------------------------------------------------
    def test_claim_approval_adds_mark_and_label_claim(self):
        claim = self._claim()
        self.assertTrue(claim.name.startswith('CLM/'))
        claim.action_submit()
        with self.assertRaises(AccessError):
            claim.with_user(self.qc_user).action_approve()
        self.assertFalse(claim.with_user(self.qc_user).can_approve)
        claim.with_user(self.safety_user).action_approve()
        self.assertEqual(claim.state, 'approved')
        self.assertEqual(claim.next_review_date, self.today.replace(year=self.today.year + 1))
        self.assertEqual(claim.review_ids.mapped('action'), ['approve', 'submit'])
        self.assertIn(self.organic, self.juice.fp_dietary_mark_ids)
        self.assertEqual(self.juice._fp_declarable_claims(), claim)
        self.assertFalse(self.juice.fp_unsupported_mark_ids)
        self.assertTrue(self.env['fp.gate'].check('label_check', self.juice)['passed'])

    def test_submitter_cannot_approve_own_claim(self):
        claim = self._claim(user=self.safety_user)
        claim.with_user(self.safety_user).action_submit()
        with self.assertRaises(UserError):
            claim.with_user(self.safety_user).action_approve()

    def test_document_validity(self):
        claim = self._claim()
        claim.document_valid_until = self.today + timedelta(days=10)
        self.assertEqual(claim.support_state, 'at_risk')
        claim.document_valid_until = self.today - timedelta(days=1)
        self.assertEqual(claim.support_state, 'unsupported')
        claim.document_valid_until = False
        self.assertEqual(claim.support_state, 'supported')

    def test_expired_document_suspends_claim(self):
        claim = self._claim()
        claim.document_valid_until = self.today + timedelta(days=60)
        claim.action_submit()
        claim.with_user(self.safety_user).action_approve()
        with freeze_time(self.today + timedelta(days=61)):
            self.env['fp.product.claim']._cron_fp_reassess_claims()
            self.assertEqual(claim.state, 'suspended')
            self.assertEqual(claim.review_ids[0].action, 'auto_suspend')
            self.assertNotIn(self.organic, self.juice.fp_dietary_mark_ids)

    def test_reject_with_reason_and_resubmit(self):
        claim = self._claim()
        claim.action_submit()
        action = claim.with_user(self.safety_user).action_open_reject()
        self.env['fp.claim.reason.wizard'].with_user(self.safety_user).with_context(
            action['context']).create({'reason': 'Wording not allowed'}).action_confirm()
        self.assertEqual(claim.state, 'draft')
        self.assertEqual(claim.review_ids[0].reason, 'Wording not allowed')
        claim.claim_text = 'Organic'
        claim.action_submit()
        claim.with_user(self.safety_user).action_approve()
        self.assertEqual(claim.state, 'approved')

    def test_one_open_claim_per_product_and_type(self):
        claim = self._claim()
        with self.assertRaises(UserError):
            self._claim(source='supply')
        claim.with_user(self.safety_user).action_withdraw('Product discontinued')
        self.assertTrue(self._claim())

    def test_label_gate_blocks_marks_without_approved_claim(self):
        self.drink.fp_dietary_mark_ids = [(4, self.organic.id), (4, self.vegan.id)]
        result = self.env['fp.gate'].check('label_check', self.drink)
        self.assertFalse(result['passed'])
        self.assertEqual(len(result['failures']), 2)
        self.assertEqual(self.drink.fp_unsupported_mark_ids, self.organic | self.vegan)
        lot = self.env['stock.lot'].create({'name': 'MJ-001', 'product_id': self.drink.product_variant_id.id})
        self.assertFalse(self.env['fp.gate'].check('label_check', lot)['passed'])

    def test_periodic_review_due_and_confirm(self):
        claim = self._approved()
        with freeze_time(claim.next_review_date):
            self.env['fp.product.claim']._cron_fp_reassess_claims()
            self.assertEqual(claim.state, 'approved')
            with self.assertRaises(AccessError):
                claim.with_user(self.qc_user).action_confirm_review()
            claim.with_user(self.safety_user).action_confirm_review()
            self.assertEqual(claim.next_review_date, fields.Date.today().replace(year=fields.Date.today().year + 1))

    def test_revise_and_suspend_remove_mark(self):
        claim = self._approved()
        claim.with_user(self.safety_user).action_suspend('Supplier fraud alert')
        self.assertNotIn(self.organic, self.juice.fp_dietary_mark_ids)
        claim.with_user(self.qc_user).action_revise('New wording')
        self.assertEqual(claim.state, 'draft')
        claim.action_submit()
        claim.with_user(self.safety_user).action_approve()
        self.assertIn(self.organic, self.juice.fp_dietary_mark_ids)

    def test_workflow_fields_cannot_be_forged(self):
        claim = self._claim(source='supply')
        with self.assertRaises(UserError):
            claim.with_user(self.qc_user).write({'state': 'approved'})
        with self.assertRaises(UserError):
            self.env['fp.product.claim'].with_user(self.qc_user).create({
                'mark_id': self.organic.id, 'product_tmpl_id': self.drink.id, 'state': 'approved'})
        claim.action_submit()
        for vals in ({'product_tmpl_id': self.drink.id}, {'source': 'manufacturing'}, {'document_type': 'other'},
                     {'document_ids': [(5, 0, 0)]}, {'document_valid_until': self.today}):
            with self.assertRaises(UserError):
                claim.with_user(self.qc_user).write(vals)
        with self.assertRaises(UserError):
            claim.unlink()

    def test_menus_and_forms(self):
        visible = self.env['ir.ui.menu'].with_user(self.qc_user)._visible_menu_ids()
        self.assertIn(self.env.ref('fp_safety.menu_fp_product_claims').id, visible)
        claim = self._claim()
        with Form(claim.with_user(self.qc_user)) as form:
            form.claim_text = 'Organic juice'
        self.assertEqual(Form(self.juice.with_user(self.qa_user)).fp_claim_count, 1)
