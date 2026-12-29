# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import tagged

from .common import FpSafetyCommon


@tagged('post_install', '-at_install')
class TestVisitManagement(FpSafetyCommon):

    def setUp(self):
        super().setUp()
        self.plant = self.env['stock.warehouse'].search([], limit=1)
        self.reception_user = self.env['res.users'].create({
            'name': 'Site Reception',
            'login': 'fp_visit_reception_user',
            'email': 'reception@example.com',
            'group_ids': [(6, 0, [
                self.env.ref('base.group_user').id,
                self.env.ref('fp_safety.group_fp_visit_reception').id,
            ])],
        })
        self.host_user = self.env['res.users'].create({
            'name': 'Plant Host',
            'login': 'fp_visit_host_user',
            'email': 'host@example.com',
            'group_ids': [(6, 0, [
                self.env.ref('base.group_user').id,
                self.env.ref('fp_base.group_fp_user').id,
            ])],
        })
        self.restricted_area = self.env['fp.production.area'].create({
            'name': 'High-Care RTE Packaging',
            'plant_id': self.plant.id,
            'area_type': 'high_care',
            'restricted': True,
            'escort_required': True,
        })
        self.lot = self.env['stock.lot'].create({
            'name': 'LOT-VIS-001',
            'product_id': self.food.product_variant_id.id,
        })

    def _create_visit(self, user=None, **extra):
        vals = {
            'visit_type': 'visitor',
            'visitor_name': 'Jane Auditor',
            'organization_name': 'Global Food Certifiers',
            'purpose': 'Annual BRCGS audit',
            'plant_id': self.plant.id,
            'host_id': self.host_user.id,
            'department_name': 'Quality Assurance',
            'area_ids': [(6, 0, [self.restricted_area.id])],
        }
        vals.update(extra)
        env = self.env(user=user) if user else self.env
        return env['fp.visit'].create(vals)

    def _complete_compliance_and_induction(self, visit, user=None):
        v = visit.with_user(user) if user else visit
        v.write({
            'hygiene_communicated': True,
            'handwashing_ack': True,
            'personal_hygiene_declared': True,
            'illness_risk_cleared': True,
            'jewellery_restricted_ack': True,
            'food_safety_instructions_ack': True,
            'allergen_awareness_ack': True,
            'ppe_hairnet': True,
            'ppe_coat': True,
            'ppe_footwear': True,
            'visitor_acknowledged': True,
            'acknowledgement_signature': 'Jane Auditor',
            'escort_id': self.host_user.id,
            'badge_number': visit.badge_number or 'BADGE-%s' % visit.id,
        })
        v.action_complete_induction()

    def _approve(self, visit):
        visit.with_user(self.reception_user).action_submit_approval()
        visit.with_user(self.safety_user).action_approve()

    def _check_out(self, visit):
        visit.with_user(self.reception_user).write({'badge_returned': True, 'host_checkout_confirmed': True})
        visit.with_user(self.reception_user).action_check_out()

    def test_visitor_group_approval_hygiene_induction_and_lifecycle(self):
        visit = self._create_visit(
            user=self.reception_user,
            is_group_visit=True,
            badge_number='BADGE-101',
            visitor_ids=[(0, 0, {'name': 'Bob Co-Auditor', 'organization': 'Global Food Certifiers',
                                 'badge_number': 'BADGE-102', 'hygiene_ack': True, 'induction_ack': True})],
        )
        self.assertEqual(visit.visitor_count, 2)
        self.assertTrue(visit.has_restricted_area)

        # Cannot check in while draft
        with self.assertRaises(UserError):
            visit.with_user(self.reception_user).action_check_in()

        visit.with_user(self.reception_user).action_submit_approval()
        self.assertEqual(visit.state, 'pending_approval')

        # Reception / plain user cannot approve
        with self.assertRaises(UserError):
            visit.with_user(self.reception_user).action_approve()

        visit.with_user(self.safety_user).action_approve()
        self.assertEqual(visit.state, 'approved')

        # Restricted-area check-in blocked until hygiene & induction completed
        with self.assertRaises(UserError):
            visit.with_user(self.reception_user).action_check_in()

        self._complete_compliance_and_induction(visit, user=self.reception_user)
        self.assertTrue(visit.hygiene_compliant)
        self.assertTrue(visit.induction_completed)

        visit.with_user(self.reception_user).action_check_in()
        self.assertEqual(visit.state, 'checked_in')

        # Duplicate check-in blocked
        with self.assertRaises(UserError):
            visit.with_user(self.reception_user).action_check_in()

        # Check-out blocked if badge issued and not returned
        with self.assertRaises(UserError):
            visit.with_user(self.reception_user).action_check_out()

        visit.with_user(self.reception_user).write({'badge_returned': True, 'host_checkout_confirmed': True})
        # The group member's badge is still out
        with self.assertRaises(UserError):
            visit.with_user(self.reception_user).action_check_out()
        visit.visitor_ids.with_user(self.reception_user).write({'badge_returned': True})
        visit.with_user(self.reception_user).action_check_out()
        self.assertEqual(visit.state, 'checked_out')

        visit.with_user(self.reception_user).action_complete()
        self.assertEqual(visit.state, 'completed')

        # Immutability & delete restrictions
        with self.assertRaises(UserError):
            visit.with_user(self.reception_user).write({'visitor_name': 'Tampered'})
        with self.assertRaises(AccessError):
            visit.with_user(self.reception_user).unlink()
        with self.assertRaises(UserError):
            visit.with_user(self.safety_user).unlink()

    def test_overdue_checkout_and_rejection(self):
        past_departure = fields.Datetime.now() - timedelta(hours=2)
        visit = self._create_visit(user=self.reception_user, expected_departure=past_departure)
        visit.with_user(self.reception_user).action_submit_approval()
        visit.with_user(self.safety_user).action_approve()
        self._complete_compliance_and_induction(visit, user=self.reception_user)
        visit.with_user(self.reception_user).action_check_in()

        self.assertTrue(visit.is_overdue_checkout)
        overdue = self.env['fp.visit'].search([('is_overdue_checkout', '=', True)])
        self.assertIn(visit, overdue)

        # Rejection workflow
        visit2 = self._create_visit(user=self.reception_user, visitor_name='Rejected Guest')
        visit2.with_user(self.reception_user).action_submit_approval()
        with self.assertRaises(UserError):
            visit2.with_user(self.safety_user).action_reject()
        visit2.with_user(self.safety_user).action_reject(reason='Unscheduled visit during sanitation.')
        self.assertEqual(visit2.state, 'rejected')

    def test_contractor_work_authorization_and_completion(self):
        visit = self._create_visit(
            user=self.reception_user,
            visit_type='contractor',
            visitor_name='Tech Mike',
            contractor_company='CoolTech Refrigeration',
            work_description='Chiller compressor valve replacement',
            work_location='Chiller Room 2',
            supervisor_id=self.host_user.id,
        )
        visit.with_user(self.reception_user).action_submit_approval()
        visit.with_user(self.safety_user).action_approve()
        self._complete_compliance_and_induction(visit, user=self.reception_user)

        # Blocked without work_authorization_ref or maintenance_request_id
        with self.assertRaises(UserError):
            visit.with_user(self.reception_user).action_check_in()

        visit.with_user(self.reception_user).write({'work_authorization_ref': 'WO-2026-88'})
        visit.with_user(self.reception_user).action_check_in()
        self._check_out(visit)

        # Cannot complete contractor visit without work completion confirmation
        with self.assertRaises(UserError):
            visit.with_user(self.reception_user).action_complete()

        visit.with_user(self.host_user).action_confirm_work_completed()
        visit.with_user(self.reception_user).action_complete()
        self.assertEqual(visit.state, 'completed')

    def test_incident_creates_ncr_capa_and_hold(self):
        visit = self._create_visit(user=self.reception_user)
        visit.with_user(self.reception_user).action_submit_approval()
        visit.with_user(self.safety_user).action_approve()
        self._complete_compliance_and_induction(visit, user=self.reception_user)
        visit.with_user(self.reception_user).action_check_in()

        action = visit.with_user(self.host_user).action_raise_incident()
        self.assertEqual(action['res_model'], 'fp.incident')
        self.assertEqual(action['context']['default_source'], 'visit')
        self.assertEqual(action['context']['default_source_model'], 'fp.visit')
        self.assertEqual(action['context']['default_source_res_id'], visit.id)
        inc = self.env['fp.incident'].with_user(self.host_user).with_context(**action['context']).create({
            'visit_incident_type': 'ppe_non_compliance',
            'category': 'physical',
            'severity': 'critical',
            'production_area_id': self.restricted_area.id,
            'description': 'Visitor removed hairnet inside High-Care packaging room.',
            'lot_ids': [(0, 0, {'lot_id': self.lot.id})],
        })
        self.assertEqual(visit.state, 'incident_reported')
        self.assertEqual(inc.source, 'visit')
        self.assertEqual(inc.source_model, 'fp.visit')
        self.assertEqual(inc.source_res_id, visit.id)
        self.assertEqual(visit.with_user(self.reception_user).fp_incident_count, 1)
        self.assertEqual(visit.with_user(self.host_user).action_view_incidents()['res_id'], inc.id)
        self.assertEqual(inc.with_user(self.safety_user).action_open_source()['res_id'], visit.id)

        inc.with_user(self.safety_user).action_start_investigation()
        inc.with_user(self.safety_user).action_hold_lots()
        self.assertTrue(inc.lot_ids.hold_id)
        self.assertEqual(inc.lot_ids.hold_id.reason_id.code, 'food_safety_incident')
        self.assertTrue(inc.ncr_id)
        self.assertEqual(inc.ncr_id.severity, 'critical')
        self.assertTrue(inc.capa_id)


    # ----- added: registration, entry controls, exit controls, integrity, security -----

    def test_registration_validations(self):
        no_area = self._create_visit(area_ids=[(5, 0, 0)])
        with self.assertRaises(UserError):
            no_area.action_submit_approval()
        past = self._create_visit(visit_date=fields.Date.context_today(self.env['fp.visit']) - timedelta(days=1))
        with self.assertRaises(UserError):
            past.action_submit_approval()
        contractor = self._create_visit(visit_type='contractor')
        with self.assertRaises(UserError):
            contractor.action_submit_approval()  # no scope of work / supervisor
        with self.assertRaises(ValidationError):
            self._create_visit(
                expected_arrival=fields.Datetime.now(),
                expected_departure=fields.Datetime.now() - timedelta(hours=1))
        with self.assertRaises(ValidationError):
            self._create_visit(
                work_start_date=fields.Datetime.now(), work_end_date=fields.Datetime.now() - timedelta(hours=1))

    def test_escort_and_ppe_required_by_area(self):
        self.restricted_area.ppe_gloves_required = True
        visit = self._create_visit()
        self.assertTrue(visit.escort_required)
        with self.assertRaises(ValidationError):
            visit.write({'escort_required': False})
        self._approve(visit)
        self._complete_compliance_and_induction(visit, user=self.reception_user)
        with self.assertRaises(UserError):
            visit.with_user(self.reception_user).action_check_in()  # gloves missing
        visit.with_user(self.reception_user).write({'ppe_gloves': True, 'escort_id': False})
        with self.assertRaises(UserError):
            visit.with_user(self.reception_user).action_check_in()  # no escort
        visit.with_user(self.reception_user).write({'escort_id': self.host_user.id, 'badge_number': False})
        with self.assertRaises(UserError):
            visit.with_user(self.reception_user).action_check_in()  # no badge for restricted area
        visit.with_user(self.reception_user).write({'badge_number': 'B-1'})
        visit.with_user(self.reception_user).action_check_in()
        self.assertEqual(visit.state, 'checked_in')
        visit.with_user(self.reception_user).write({'badge_returned': True})
        with self.assertRaises(UserError):
            visit.with_user(self.reception_user).action_check_out()  # host has not confirmed exit
        visit.with_user(self.reception_user).write({'host_checkout_confirmed': True})
        visit.with_user(self.reception_user).action_check_out()

    def test_group_members_must_acknowledge_before_entry(self):
        visit = self._create_visit(is_group_visit=True, visitor_ids=[(0, 0, {'name': 'Guest 2', 'badge_number': 'B-2'})])
        self._approve(visit)
        self._complete_compliance_and_induction(visit, user=self.reception_user)
        with self.assertRaises(UserError):
            visit.with_user(self.reception_user).action_check_in()
        visit.visitor_ids.write({'hygiene_ack': True, 'induction_ack': True})
        visit.with_user(self.reception_user).action_check_in()

    def test_low_risk_office_visit_needs_no_food_area_controls(self):
        office = self.env['fp.production.area'].create({
            'name': 'Reception', 'plant_id': self.plant.id, 'area_type': 'office', 'restricted': False,
            'escort_required': False, 'ppe_hairnet_required': False, 'ppe_coat_required': False,
            'ppe_footwear_required': False,
            'hygiene_communicated_required': False, 'handwashing_required': False,
            'personal_hygiene_required': False, 'illness_risk_required': False,
            'jewellery_restricted_required': False, 'food_safety_instructions_required': False})
        visit = self._create_visit(area_ids=[(6, 0, office.ids)])
        self._approve(visit)
        visit.with_user(self.reception_user).action_check_in()
        visit.with_user(self.reception_user).action_check_out()
        visit.with_user(self.reception_user).action_complete()
        self.assertEqual(visit.state, 'completed')

    def test_area_hygiene_and_ppe_flags_validated_on_checkin(self):
        allergen_area = self.env['fp.production.area'].create({
            'name': 'Nut Packing', 'plant_id': self.plant.id, 'area_type': 'high_care',
            'restricted': False, 'escort_required': False,
            'allergen_awareness_required': True, 'ppe_gloves_required': True,
            'ppe_hairnet_required': False, 'ppe_coat_required': False, 'ppe_footwear_required': False,
            'hygiene_communicated_required': False, 'handwashing_required': False,
            'personal_hygiene_required': False, 'illness_risk_required': False,
            'jewellery_restricted_required': False, 'food_safety_instructions_required': False,
        })
        visit = self._create_visit(area_ids=[(6, 0, allergen_area.ids)])
        self._approve(visit)
        with self.assertRaises(UserError):
            visit.with_user(self.reception_user).action_check_in()
        visit.with_user(self.reception_user).write({'allergen_awareness_ack': True})
        with self.assertRaises(UserError):
            visit.with_user(self.reception_user).action_check_in()
        visit.with_user(self.reception_user).write({'ppe_gloves': True})
        visit.with_user(self.reception_user).action_check_in()
        self.assertEqual(visit.state, 'checked_in')

    def test_check_in_only_on_approved_date(self):
        tomorrow = fields.Date.context_today(self.env['fp.visit']) + timedelta(days=1)
        visit = self._create_visit(visit_date=tomorrow)
        self._approve(visit)
        self._complete_compliance_and_induction(visit, user=self.reception_user)
        with self.assertRaises(UserError):
            visit.with_user(self.reception_user).action_check_in()

    def test_approved_scope_locked_until_reset(self):
        other_area = self.env['fp.production.area'].create({'name': 'Raw intake', 'plant_id': self.plant.id})
        visit = self._create_visit()
        self._approve(visit)
        with self.assertRaises(UserError):
            visit.with_user(self.reception_user).write({'area_ids': [(4, other_area.id)]})
        visit.with_user(self.reception_user).action_reset_to_draft()
        self.assertEqual(visit.state, 'draft')
        self.assertFalse(visit.approved_by)
        visit.with_user(self.reception_user).write({'area_ids': [(4, other_area.id)]})
        self._approve(visit)
        self.assertIn(other_area, visit.area_ids)

    def test_induction_and_work_completion_only_through_actions(self):
        visit = self._create_visit()
        with self.assertRaises(UserError):
            visit.write({'induction_completed': True})
        with self.assertRaises(UserError):
            self._create_visit(induction_completed=True)
        with self.assertRaises(UserError):
            visit.action_complete_induction()  # visitor has not acknowledged
        with self.assertRaises(UserError):
            visit.with_user(self.host_user).action_confirm_work_completed()  # not a contractor visit

    def test_cancel_rules_and_copy_resets_declarations(self):
        visit = self._create_visit()
        self._complete_compliance_and_induction(visit)
        copy = visit.copy()
        self.assertFalse(copy.induction_completed)
        self.assertFalse(copy.hygiene_compliant)
        self.assertFalse(copy.illness_risk_cleared)
        visit.action_submit_approval()
        visit.with_user(self.safety_user).action_reject(reason='Not needed')
        with self.assertRaises(UserError):
            visit.action_cancel()
        copy.action_cancel()
        self.assertEqual(copy.state, 'cancelled')
        with self.assertRaises(UserError):
            copy.write({'purpose': 'Changed'})

    def test_contractor_tools_supervisor_and_hygiene_signoff(self):
        equipment = self.env['maintenance.equipment'].create({'name': 'Slicer', 'fp_food_contact': True})
        request = self.env['maintenance.request'].create({'name': 'Replace blade', 'equipment_id': equipment.id})
        visit = self._create_visit(
            visit_type='contractor', visitor_name='Blade Tech', work_description='Replace slicer blade',
            supervisor_id=self.host_user.id, maintenance_request_id=request.id,
            tool_list='Torque wrench, 2 spanners, blade kit')
        self._approve(visit)
        self._complete_compliance_and_induction(visit, user=self.reception_user)
        visit.with_user(self.reception_user).action_check_in()
        with self.assertRaises(UserError):
            visit.with_user(self.reception_user).action_confirm_work_completed()  # reception is not supervisor
        visit.with_user(self.host_user).action_confirm_work_completed()
        with self.assertRaises(UserError):
            visit.with_user(self.host_user).action_confirm_work_completed()  # already confirmed
        with self.assertRaises(UserError):
            self._check_out(visit)  # tools not counted out
        visit.with_user(self.reception_user).write({'tools_reconciled': True})
        self._check_out(visit)
        self.assertTrue(self.reception_user.has_group('fp_safety.group_fp_safety_hygiene'))
        with self.assertRaises(UserError):
            visit.with_user(self.reception_user).action_complete()  # no hygiene sign-off
        signoff = self.env['fp.hygiene.signoff'].create({
            'request_id': request.id, 'food_grade_lubricant': True, 'tools_counted': True,
            'area_cleaned': True, 'no_loose_parts': True})
        signoff.with_user(self.safety_user).action_verify()
        visit.with_user(self.reception_user).action_complete()
        self.assertEqual(visit.state, 'completed')

    def test_incident_rules(self):
        visit = self._create_visit()
        with self.assertRaises(UserError):
            visit.action_raise_incident()
        with self.assertRaises(ValidationError):
            self.env['fp.incident'].create({
                'title': 'Early incident', 'description': 'Before arrival', 'plant_id': self.plant.id,
                'source': 'visit', 'source_model': 'fp.visit', 'source_res_id': visit.id})
        self._approve(visit)
        self._complete_compliance_and_induction(visit, user=self.reception_user)
        visit.with_user(self.reception_user).action_check_in()
        action = visit.with_user(self.host_user).action_raise_incident()
        inc = self.env['fp.incident'].with_user(self.host_user).with_context(**action['context']).create({
            'visit_incident_type': 'unauthorized_access', 'category': 'other', 'severity': 'major',
            'description': 'Entered allergen room without escort.'})
        self.assertEqual(visit.state, 'incident_reported')
        self.assertEqual(inc.source, 'visit')
        inc2 = self.env['fp.incident'].with_user(self.host_user).with_context(**action['context']).create({
            'visit_incident_type': 'hygiene_violation', 'category': 'biological', 'severity': 'minor',
            'description': 'Skipped handwashing station.'})
        self.assertEqual(visit.fp_incident_count, 2)
        list_action = visit.with_user(self.safety_user).action_view_incidents()
        self.assertEqual(set(list_action['domain'][0][2]), {inc.id, inc2.id})
        inc.with_user(self.safety_user).action_start_investigation()
        with self.assertRaises(UserError):
            inc.with_user(self.safety_user).unlink()
        # Visitor can still be checked out after an incident.
        self._check_out(visit)
        self.assertEqual(visit.state, 'checked_out')

    def test_id_document_hidden_from_plain_users(self):
        visit = self._create_visit(id_document_ref='P1234567')
        self.assertEqual(visit.with_user(self.reception_user).id_document_ref, 'P1234567')
        with self.assertRaises(AccessError):
            visit.with_user(self.host_user).read(['id_document_ref'])

    def test_schedule_dates_and_active_badge_uniqueness(self):
        t0 = fields.Datetime.now()
        with self.assertRaises(ValidationError):
            self._create_visit(
                user=self.reception_user,
                expected_arrival=t0,
                expected_departure=t0 - timedelta(hours=1),
            )
        with self.assertRaises(ValidationError):
            self._create_visit(
                user=self.reception_user,
                visit_type='contractor',
                work_start_date=t0,
                work_end_date=t0 - timedelta(hours=1),
            )
        v1 = self._create_visit(user=self.reception_user, badge_number='UNIQ-01')
        v1.with_user(self.reception_user).action_submit_approval()
        v1.with_user(self.safety_user).action_approve()
        self._complete_compliance_and_induction(v1, user=self.reception_user)
        v1.with_user(self.reception_user).action_check_in()

        v2 = self._create_visit(user=self.reception_user, visitor_name='Second Visitor', badge_number='UNIQ-01')
        v2.with_user(self.reception_user).action_submit_approval()
        v2.with_user(self.safety_user).action_approve()
        self._complete_compliance_and_induction(v2, user=self.reception_user)
        with self.assertRaises(UserError):
            v2.with_user(self.reception_user).action_check_in()

    def test_additional_plant_group_badge_and_incident_validations(self):
        other_plant = self.env['stock.warehouse'].create({'name': 'Plant B', 'code': 'PLB'})
        other_area = self.env['fp.production.area'].create({
            'name': 'Plant B Reception', 'plant_id': other_plant.id,
        })
        # Area from another plant rejected
        with self.assertRaises(ValidationError):
            self._create_visit(area_ids=[(6, 0, [other_area.id])])

        # Empty group visit rejected on submit
        empty_grp = self._create_visit(user=self.reception_user, is_group_visit=True)
        with self.assertRaises(UserError):
            empty_grp.with_user(self.reception_user).action_submit_approval()

        # Duplicate badge within same group visit rejected on check-in
        dup_grp = self._create_visit(
            user=self.reception_user,
            is_group_visit=True,
            badge_number='DUP-01',
            visitor_ids=[(0, 0, {
                'name': 'Guest Two', 'badge_number': 'DUP-01', 'hygiene_ack': True, 'induction_ack': True,
            })],
        )
        self._approve(dup_grp)
        self._complete_compliance_and_induction(dup_grp, user=self.reception_user)
        with self.assertRaises(UserError):
            dup_grp.with_user(self.reception_user).action_check_in()

        # Incident time before check-in or in future, or area from wrong plant rejected
        dup_grp.visitor_ids[0].badge_number = 'DUP-02'
        dup_grp.with_user(self.reception_user).action_check_in()
        base_vals = {
            'title': 'Visitor check', 'plant_id': self.plant.id,
            'source': 'visit', 'source_model': 'fp.visit', 'source_res_id': dup_grp.id,
        }
        with self.assertRaises(ValidationError):
            self.env['fp.incident'].create(dict(
                base_vals, discovered_on=dup_grp.checkin_time - timedelta(minutes=10), description='Too early'))
        with self.assertRaises(ValidationError):
            self.env['fp.incident'].create(dict(
                base_vals, discovered_on=fields.Datetime.now() + timedelta(hours=1), description='In future'))
        with self.assertRaises(ValidationError):
            self.env['fp.incident'].create(dict(
                base_vals, production_area_id=other_area.id, description='Wrong plant area'))
