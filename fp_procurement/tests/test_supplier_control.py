from ast import literal_eval
from datetime import timedelta

from odoo import fields
from odoo.exceptions import UserError, ValidationError
from odoo.tests.common import TransactionCase


class TestSupplierControl(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.partner = cls.env['res.partner'].create({'name': 'Control Vendor'})
        cls.approval = cls.env['vendor.approval'].create({
            'partner_id': cls.partner.id,
            'valid_until': fields.Date.today() + timedelta(days=60),
            'state': 'approved',
        })
        cls.manager = cls.env['res.users'].create({
            'name': 'Supplier Control Manager',
            'login': 'supplier_control_manager',
            'group_ids': [(6, 0, [cls.env.ref('fp_procurement.group_gate_manager').id])],
        })

    # ------------------------------------------------------------------
    # Reweigh chatter
    # ------------------------------------------------------------------
    def test_01_reweigh_posts_one_readable_note(self):
        entry = self.env['gate.entry'].create({
            'vehicle_number': 'TN99ZZ0001',
            'driver_name': 'Suresh Nair',
            'partner_id': self.partner.id,
            'inspection_skipped': True,
        })
        ticket = self.env['weighbridge.ticket'].create({'gate_entry_id': entry.id, 'gross_weight': 8000.0})
        ticket.tare_weight = 5000.0
        ticket.action_record_weight()
        ticket.action_validate()
        before = ticket.message_ids
        ticket.action_reweigh(reason='mistake')
        new_messages = ticket.message_ids - before
        self.assertEqual(len(new_messages), 1, 'Reweigh must post a single chatter note.')
        body = str(new_messages.body)
        self.assertIn('Reweigh #1 requested', body)
        self.assertIn('mistake', body)
        self.assertNotIn('&lt;b&gt;', body, 'The note must not show raw HTML tags.')
        self.assertNotIn('&amp;rarr;', body)
        self.assertEqual(ticket.net_weight, 0.0, 'Net weight is pending until the tare is recorded again.')
        audit = self.env['fp.audit.log'].search([
            ('res_model', '=', 'weighbridge.ticket'), ('res_id', '=', ticket.id), ('reason', '=', 'mistake'),
        ])
        self.assertTrue(audit, 'The reweigh must be logged with its reason in the fp_base audit log.')

    # ------------------------------------------------------------------
    # Scorecard
    # ------------------------------------------------------------------
    def _scorecard(self, partner=None):
        return self.env['supplier.scorecard'].create({
            'partner_id': (partner or self.partner).id,
            'line_ids': [
                (0, 0, {'name': 'Packaging', 'score': 80.0, 'weight': 1.0}),
                (0, 0, {'name': 'Service', 'score': 60.0, 'weight': 3.0}),
            ],
        })

    def test_02_scorecard_weighted_total_and_confirm(self):
        card = self._scorecard()
        self.assertAlmostEqual(card.total_score, 65.0)
        self.assertEqual(card.grade, 'c')
        card.with_user(self.manager).action_confirm()
        self.assertEqual(card.state, 'confirmed')
        self.assertAlmostEqual(self.partner.supplier_score, 65.0)
        self.assertEqual(self.partner.supplier_grade, 'c')
        with self.assertRaises(UserError):
            card.action_compute_scores()

    def test_02b_criteria_drive_the_card(self):
        Criterion = self.env['supplier.scorecard.criterion']
        Card = self.env['supplier.scorecard']
        manual = Criterion.create({'name': 'Cold chain discipline', 'code': 'cold_chain', 'weight': 5.0})
        card = Card.create({'partner_id': self.partner.id})
        card.action_compute_scores()
        line = card.line_ids.filtered(lambda l: l.criterion_id == manual)
        self.assertTrue(line, 'An active manual criterion is added to the card.')
        self.assertEqual((line.source, line.score, line.weight), ('manual', 0.0, 5.0))

        manual.active = False
        card2 = Card.create({'partner_id': self.partner.id})
        card2.action_compute_scores()
        self.assertNotIn(manual, card2.line_ids.criterion_id, 'An archived criterion is not added to new cards.')

        vehicle = Criterion.search([('provider_code', '=', 'vehicle_inspection')])
        vehicle.active = False
        card3 = Card.create({'partner_id': self.partner.id})
        card3.action_compute_scores()
        self.assertFalse(card3.line_ids.filtered(lambda l: l.code == 'vehicle_inspection'),
                         'An archived calculated criterion is not calculated any more.')

        with self.assertRaises(ValidationError):
            Criterion.create({'name': 'Zero weight', 'code': 'zero_weight', 'weight': 0.0})
        with self.assertRaises(ValidationError):
            Criterion.create({'name': 'Second on-time', 'code': 'second_on_time',
                              'provider_code': 'on_time_delivery'})

    def test_02c_calculated_line_is_automatic_and_name_optional(self):
        Criterion = self.env['supplier.scorecard.criterion']
        Card = self.env['supplier.scorecard']
        on_time = Criterion.search([('provider_code', '=', 'on_time_delivery')])
        # A calculated criterion entered by hand is still a calculated line, and needs no typed name.
        card = Card.create({'partner_id': self.partner.id, 'line_ids': [
            (0, 0, {'criterion_id': on_time.id, 'score': 90.0, 'weight': 10.0}),
        ]})
        self.assertEqual(card.line_ids.name, on_time.name)
        self.assertEqual(card.line_ids.source, 'auto')
        # A new draft gets its active manual criteria without pressing Apply Criteria.
        manual = Criterion.create({'name': 'Auto manual', 'code': 'auto_manual', 'weight': 5.0})
        fresh = Card.create({'partner_id': self.partner.id})
        self.assertIn(manual, fresh.line_ids.criterion_id)

    def test_02d_questionnaire_onchange_fills_questions(self):
        questionnaire = self.env['supplier.questionnaire'].search([], limit=1)
        self.assertTrue(questionnaire.question_ids, 'The seeded questionnaire has questions.')
        draft = self.env['supplier.risk.assessment'].new({
            'partner_id': self.partner.id, 'questionnaire_id': questionnaire.id})
        draft._onchange_questionnaire_id()
        self.assertEqual(len(draft.answer_ids), len(questionnaire.question_ids))

    def test_02e_certificate_without_expiry_is_pending_not_expired(self):
        cert = self.env['supplier.certificate'].new({'partner_id': self.partner.id})
        self.assertEqual(cert.state, 'pending')

    def test_03_approval_needs_passing_scorecard(self):
        partner = self.env['res.partner'].create({'name': 'New Vendor'})
        approval = self.env['vendor.approval'].create({
            'partner_id': partner.id,
            'valid_until': fields.Date.today() + timedelta(days=30),
        })
        with self.assertRaises(UserError):
            approval.with_user(self.manager).action_approve()
        weak = self.env['supplier.scorecard'].create({
            'partner_id': partner.id,
            'line_ids': [(0, 0, {'name': 'Overall', 'score': 40.0, 'weight': 1.0})],
        })
        weak.with_user(self.manager).action_confirm()
        with self.assertRaises(UserError):
            approval.with_user(self.manager).action_approve()
        good = self.env['supplier.scorecard'].create({
            'partner_id': partner.id,
            'date_to': fields.Date.today() + timedelta(days=1),
            'line_ids': [(0, 0, {'name': 'Overall', 'score': 90.0, 'weight': 1.0})],
        })
        good.with_user(self.manager).action_confirm()
        self.assertFalse(partner.vendor_approved)
        approval.with_user(self.manager).action_approve()
        self.assertEqual(approval.state, 'approved')
        self.assertEqual(approval.scorecard_id, good)

        # the vendor is flagged approved and offered on gate entries; suspending or expiry removes it
        self.assertTrue(partner.vendor_approved)
        domain = self.env['gate.entry']._fields['partner_id'].domain
        self.assertIn(partner, self.env['res.partner'].search(literal_eval(domain)))
        approval.with_user(self.manager).action_suspend()
        self.assertFalse(partner.vendor_approved)
        approval.write({'state': 'approved', 'valid_until': fields.Date.today() - timedelta(days=1),
                        'valid_from': fields.Date.today() - timedelta(days=10)})
        self.assertFalse(partner.vendor_approved, 'an expired approval does not count')
        approval.valid_until = fields.Date.today() + timedelta(days=5)
        self.assertTrue(partner.vendor_approved)
        self.env.cr.execute("UPDATE vendor_approval SET valid_until = %s WHERE id = %s",
                            (fields.Date.today() - timedelta(days=1), approval.id))
        approval.invalidate_recordset(['valid_until'])
        self.env['vendor.approval']._cron_sync_vendor_approved()
        self.assertFalse(partner.vendor_approved, 'the daily check clears expired approvals')

    # ------------------------------------------------------------------
    # Risk rating and questionnaires
    # ------------------------------------------------------------------
    def test_04_risk_rating(self):
        questionnaire = self.env['supplier.questionnaire'].create({
            'name': 'Test questionnaire',
            'question_ids': [
                (0, 0, {'name': 'HACCP plan?', 'risk_answer': 'no', 'weight': 5, 'is_critical': True}),
                (0, 0, {'name': 'Certified?', 'risk_answer': 'no', 'weight': 5}),
            ],
        })
        assessment = self.env['supplier.risk.assessment'].create({
            'partner_id': self.partner.id,
            'questionnaire_id': questionnaire.id,
        })
        self.assertEqual(len(assessment.answer_ids), 2, 'Questions are copied on creation.')
        with self.assertRaises(UserError):
            assessment.with_user(self.manager).action_confirm()
        first, second = assessment.answer_ids.sorted('id')
        first.answer = 'yes'
        second.answer = 'yes'
        self.assertEqual(assessment.risk_level, 'low')
        second.answer = 'no'
        self.assertEqual(assessment.risk_score, 50.0)
        self.assertEqual(assessment.risk_level, 'high')
        second.answer = 'yes'
        first.answer = 'no'
        self.assertTrue(assessment.critical_hit)
        self.assertEqual(assessment.risk_level, 'high')
        assessment.with_user(self.manager).action_confirm()
        self.assertEqual(self.partner.supplier_risk_level, 'high')
        self.assertTrue(assessment.next_review_date)

    # ------------------------------------------------------------------
    # Certificate expiry control
    # ------------------------------------------------------------------
    def test_05_mandatory_certificate_blocks_supplier(self):
        hooks = self.env['arrival.hooks']
        ctype = self.env['supplier.certificate.type'].create({'name': 'Test HACCP', 'mandatory': True})
        self.assertFalse(hooks.check_supplier_approved(self.partner), 'No certificate: blocked.')
        cert = self.env['supplier.certificate'].create({'review_state': 'approved', 
            'partner_id': self.partner.id,
            'type_id': ctype.id,
            'expiry_date': fields.Date.today() + timedelta(days=200),
        })
        self.assertEqual(cert.state, 'valid')
        self.assertTrue(hooks.check_supplier_approved(self.partner))
        cert.expiry_date = fields.Date.today() + timedelta(days=10)
        self.assertEqual(cert.state, 'expiring')
        self.assertTrue(hooks.check_supplier_approved(self.partner))
        cert.expiry_date = fields.Date.today() - timedelta(days=1)
        self.assertEqual(cert.state, 'expired')
        self.assertFalse(hooks.check_supplier_approved(self.partner), 'Expired: blocked.')
        self.assertTrue(hooks.check_supplier_certificates(self.partner))
        # a certificate waiting for review does not count
        pending = self.env['supplier.certificate'].create({
            'partner_id': self.partner.id,
            'type_id': ctype.id,
            'expiry_date': fields.Date.today() + timedelta(days=300),
            'review_state': 'pending',
            'source': 'portal',
        })
        self.assertFalse(hooks.check_supplier_approved(self.partner))
        pending.with_user(self.manager).action_approve_review()
        self.assertTrue(hooks.check_supplier_approved(self.partner))

    def test_06_certificate_cron_runs(self):
        ctype = self.env['supplier.certificate.type'].create({'name': 'Cron type'})
        cert = self.env['supplier.certificate'].create({'review_state': 'approved', 
            'partner_id': self.partner.id,
            'type_id': ctype.id,
            'expiry_date': fields.Date.today() + timedelta(days=5),
        })
        self.env['supplier.certificate']._cron_check_expiry()
        self.assertEqual(cert.state, 'expiring')
        self.assertEqual(cert.last_alert_state, 'expiring')

    # ------------------------------------------------------------------
    # Audit scheduling
    # ------------------------------------------------------------------
    def test_07_audit_completion_and_ncr(self):
        audit = self.env['supplier.audit'].create({
            'partner_id': self.partner.id,
            'planned_date': fields.Date.today() + timedelta(days=3),
            'finding_ids': [
                (0, 0, {'name': 'Metal detector not verified', 'severity': 'major'}),
                (0, 0, {'name': 'Label typo', 'severity': 'observation'}),
            ],
        })
        major, observation = audit.finding_ids.sorted('id')
        self.assertTrue(major.requires_scar)
        self.assertEqual(major.scar_state, 'open')
        self.assertFalse(observation.requires_scar)
        with self.assertRaises(UserError):
            audit.with_user(self.manager).action_complete()  # no result yet
        audit.write({'result': 'conditional', 'score': 72.0})
        audit.with_user(self.manager).action_complete()
        self.assertEqual(audit.state, 'done')
        self.assertTrue(audit.next_audit_date)
        self.assertTrue(major.ncr_id, 'A major finding opens an NCR in fp_base.')
        self.assertFalse(observation.ncr_id)
        with self.assertRaises(UserError):
            major.with_user(self.manager).action_close_scar()  # supplier has not answered
        major.write({'scar_response': 'Verified daily now', 'scar_state': 'submitted'})
        major.with_user(self.manager).action_close_scar()
        self.assertEqual(major.scar_state, 'closed')

    def test_08_audit_scheduler_plans_initial_audit(self):
        self.env['supplier.audit']._cron_schedule_audits()
        audits = self.env['supplier.audit'].search([('partner_id', '=', self.partner.id)])
        self.assertEqual(len(audits), 1)
        self.assertEqual(audits.audit_type, 'initial')
        self.env['supplier.audit']._cron_schedule_audits()
        self.assertEqual(
            self.env['supplier.audit'].search_count([('partner_id', '=', self.partner.id)]), 1,
            'No second audit while one is open.',
        )
