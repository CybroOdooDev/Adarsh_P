# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from unittest.mock import patch

from odoo.exceptions import AccessError, UserError
from odoo.tests import Form, tagged

from .common import FpSafetyCommon


@tagged('post_install', '-at_install')
class TestIncident(FpSafetyCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.plant = cls.env['stock.warehouse'].search([('company_id', '=', cls.env.company.id)], limit=1)
        cls.manager = cls.env['res.users'].create({
            'name': 'Incident Lead', 'login': 'fp_incident_lead', 'email': 'lead@example.com',
            'group_ids': [(6, 0, [cls.env.ref('fp_safety.group_fp_incident_manager').id,
                                  cls.env.ref('fp_base.group_fp_manager').id,
                                  cls.env.ref('stock.group_stock_user').id])],
        })
        cls.reporter = cls.env['res.users'].create({
            'name': 'Line Operator', 'login': 'fp_incident_reporter', 'email': 'op@example.com',
            'group_ids': [(6, 0, [cls.env.ref('fp_base.group_fp_user').id])],
        })
        cls.biscuit = cls.env['product.product'].create(
            {'name': 'Butter biscuits', 'is_storable': True, 'tracking': 'lot'})
        cls.lot_a = cls.env['stock.lot'].create({'name': 'BIS-001', 'product_id': cls.biscuit.id})
        cls.customer = cls.env['res.partner'].create({'name': 'Fresh Mart'})
        stock = cls.plant.lot_stock_id
        cls.env['stock.quant']._update_available_quantity(cls.biscuit, stock, 100, lot_id=cls.lot_a)
        picking = cls.env['stock.picking'].create({
            'picking_type_id': cls.plant.out_type_id.id, 'partner_id': cls.customer.id,
            'location_id': stock.id, 'location_dest_id': cls.env.ref('stock.stock_location_customers').id,
            'move_ids': [(0, 0, {'product_id': cls.biscuit.id, 'product_uom_qty': 30,
                                 'location_id': stock.id,
                                 'location_dest_id': cls.env.ref('stock.stock_location_customers').id})],
        })
        picking.action_confirm()
        picking.move_ids.move_line_ids.unlink()
        cls.env['stock.move.line'].create({
            'move_id': picking.move_ids.id, 'picking_id': picking.id, 'product_id': cls.biscuit.id,
            'lot_id': cls.lot_a.id, 'quantity': 30, 'location_id': stock.id,
            'location_dest_id': cls.env.ref('stock.stock_location_customers').id})
        picking.move_ids.picked = True
        picking.button_validate()
        cls.picking = picking

    def _incident(self, user=None, **vals):
        values = {'title': 'Metal fragment in biscuits', 'description': 'Customer found a metal piece',
                  'plant_id': self.plant.id, 'lot_ids': [(0, 0, {'lot_id': self.lot_a.id})]}
        values.update(vals)
        return self.env['fp.incident'].with_user(user or self.reporter).create(values)

    def test_report_and_reporter_rights(self):
        incident = self._incident()
        self.assertTrue(incident.name.startswith('INC/'))
        self.assertEqual(incident.state, 'reported')
        self.assertEqual(incident.lot_ids.in_stock_qty, 70)
        self.assertEqual(incident.lot_ids.delivered_qty, 30)
        self.assertTrue(incident.log_ids)
        with self.assertRaises(UserError):
            incident.action_start_investigation()
        other = self.env['res.users'].create({
            'name': 'Other', 'login': 'fp_incident_other', 'email': 'o@example.com',
            'group_ids': [(6, 0, [self.env.ref('fp_base.group_fp_user').id])]})
        with self.assertRaises(AccessError):
            incident.with_user(other).read(['title'])

    def test_full_flow_with_recall(self):
        incident = self._incident().with_user(self.manager)
        with self.assertRaises(UserError):
            incident.action_start_investigation()  # category and severity first
        incident.write({'category': 'physical', 'severity': 'critical', 'consumer_risk': 'possible'})
        incident.action_start_investigation()
        self.assertEqual(incident.state, 'investigating')
        self.assertFalse(incident.ncr_id)  # the NCR comes from the hold reason

        with self.assertRaises(UserError):
            incident.action_mark_contained()  # lot in stock, not on hold
        incident.action_hold_lots()
        self.assertEqual(incident.lot_ids.hold_id.state, 'open')
        self.assertEqual(incident.held_count, 1)
        ncr = incident.ncr_id
        self.assertTrue(ncr)
        self.assertEqual(ncr.hold_id, incident.lot_ids.hold_id)
        self.assertEqual(ncr.lot_id, incident.lot_ids.lot_id)
        self.assertEqual(ncr.hold_reason_id.code, 'food_safety_incident')
        self.assertEqual(ncr.source_res_id, incident.id)
        self.assertEqual(ncr.severity, 'critical')
        self.assertTrue(incident.capa_id)
        self.assertEqual(incident.capa_id.ncr_id, ncr)
        self.assertEqual(incident.capa_id.product_id, incident.lot_ids.product_id)
        incident.action_trace()
        incident.action_hold_lots()  # nothing new to hold: still one NCR
        self.assertEqual(self.env['fp.ncr'].search_count([('source_res_id', '=', incident.id),
                                                          ('source_model', '=', 'fp.incident')]), 1)
        self.assertEqual(incident.recall_line_ids.partner_id, self.customer)
        self.assertEqual(incident.recall_line_ids.delivered_qty, 30)
        incident.action_mark_contained()
        self.assertEqual(incident.state, 'contained')

        incident.market_action = 'recall'
        incident.action_start_recall()
        self.assertEqual(incident.state, 'recall')
        self.assertEqual(incident.recall_approved_by, self.manager)

        with self.assertRaises(UserError) as err:
            incident.action_close()
        self.assertIn('root cause', str(err.exception))
        incident.recall_line_ids.write({'confirmed': True, 'returned_qty': 24})
        self.assertAlmostEqual(incident.recall_effectiveness, 80.0)
        incident.lot_ids.disposition = 'destroy'
        incident.write({'root_cause': 'Worn sieve mesh', 'lessons_learned': 'Weekly sieve check'})
        with self.assertRaises(UserError) as err:
            incident.action_close()
        self.assertIn('CAPA', str(err.exception))
        capas = self.env['fp.capa'].search([('ncr_id', '=', incident.ncr_id.id)])
        capas.sudo().write({'state': 'closed'})
        incident.action_close()
        self.assertEqual(incident.state, 'closed')
        self.assertEqual(incident.lot_ids.hold_id.state, 'closed')
        self.assertEqual(incident.lot_ids.hold_id.close_decision, 'reject')
        with self.assertRaises(UserError):
            incident.title = 'changed'

    def test_recall_needs_fp_manager(self):
        incident = self._incident(category='physical', severity='major').with_user(self.manager)
        incident.action_start_investigation()
        incident.action_trace()
        incident.market_action = 'withdrawal'
        only_incident = self.env['res.users'].create({
            'name': 'Only incident', 'login': 'fp_incident_only', 'email': 'io@example.com',
            'group_ids': [(6, 0, [self.env.ref('fp_safety.group_fp_incident_manager').id])]})
        with self.assertRaises(UserError):
            incident.with_user(only_incident).action_start_recall()

    def test_report_pops_up_for_other_users(self):
        other = self.env['res.users'].create({
            'name': 'Warehouse Clerk', 'login': 'fp_incident_clerk', 'email': 'clerk@example.com',
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id])]})
        messages = {}

        def record(bus, channel, notification_type, message):
            if notification_type == 'fp_incident_reported':
                messages[(channel._name, channel.id)] = message

        def received(user):
            return messages.get(('res.users', user.id)) or messages.get(('res.partner', user.partner_id.id))

        with patch.object(type(self.env['bus.bus']), '_sendone', record):
            incident = self._incident(severity='critical', category='allergen')
        self.assertTrue(received(other))
        self.assertTrue(received(self.manager))
        self.assertFalse(received(self.reporter), "The reporter is not alerted.")
        self.assertEqual(received(other)['id'], incident.id)
        self.assertTrue(received(other)['critical'])
        self.assertFalse(received(other)['can_open'])
        self.assertTrue(received(self.manager)['can_open'])

    def test_cancel_needs_reason(self):
        incident = self._incident().with_user(self.manager)
        with self.assertRaises(UserError):
            incident.action_cancel()
        incident.cancel_reason = 'False alarm: plastic from glove box, not product'
        incident.action_cancel()
        self.assertEqual(incident.state, 'cancelled')
        incident.action_reopen()
        self.assertEqual(incident.state, 'reported')

    def test_raise_from_complaint_and_foreign_body(self):
        complaint = self.env['fp.complaint'].create({
            'partner_id': self.customer.id, 'lot_id': self.lot_a.id, 'description': 'Metal in pack',
            'severity': 'major'})
        action = complaint.with_user(self.reporter).action_raise_incident()
        incident = self.env['fp.incident'].browse(action['res_id'])
        self.assertEqual(incident.source, 'complaint')
        self.assertEqual(incident.severity, 'major')
        self.assertEqual(incident.lot_ids.lot_id, self.lot_a)
        self.assertEqual(complaint.fp_incident_count, 1)
        self.assertEqual(complaint.action_view_incidents()['res_id'], incident.id)
        body = self.env['fp.foreign.body'].create({
            'body_type': self.env['fp.foreign.body']._fields['body_type'].selection[0][0],
            'found_by': self.env['fp.foreign.body']._fields['found_by'].selection[0][0],
            'found_where': 'Packing line 2', 'plant_id': self.plant.id})
        incident2 = self.env['fp.incident'].browse(body.action_raise_incident()['res_id'])
        self.assertEqual((incident2.source, incident2.category, incident2.area),
                         ('foreign_body', 'physical', 'Packing line 2'))

    def test_raise_from_visit(self):
        area = self.env['fp.production.area'].create({
            'name': 'Visit Test Area', 'plant_id': self.plant.id, 'restricted': False, 'escort_required': False,
            'hygiene_communicated_required': False, 'handwashing_required': False,
            'personal_hygiene_required': False, 'illness_risk_required': False,
            'jewellery_restricted_required': False, 'food_safety_instructions_required': False,
            'ppe_hairnet_required': False, 'ppe_coat_required': False, 'ppe_footwear_required': False,
        })
        visit = self.env['fp.visit'].create({
            'visit_type': 'visitor', 'visitor_name': 'Alex Guest', 'organization_name': 'Acme',
            'purpose': 'Tour', 'plant_id': self.plant.id, 'host_id': self.reporter.id,
            'area_ids': [(6, 0, [area.id])],
        })
        visit.action_submit_approval()
        visit.with_user(self.manager).action_approve()
        visit.action_check_in()
        action = visit.with_user(self.reporter).action_raise_incident()
        with Form(self.env['fp.incident'].with_user(self.reporter).with_context(**action['context'])) as form:
            form.visit_incident_type = 'safety_incident'
            form.description = 'Slipped near packing belt.'
            incident = form.save()
        self.assertEqual((incident.source, incident.source_model, incident.source_res_id),
                         ('visit', 'fp.visit', visit.id))
        self.assertEqual(incident.visit_incident_type, 'safety_incident')
        self.assertEqual(visit.state, 'incident_reported')
        self.assertEqual(visit.fp_incident_count, 1)
        self.assertEqual(incident.with_user(self.manager).action_open_source()['res_id'], visit.id)
        self.assertEqual(visit.with_user(self.manager).action_view_incidents()['res_id'], incident.id)

    def test_reports_render(self):
        incident = self._incident(category='physical', severity='minor')
        for xmlid in ('fp_safety.action_report_fp_incident', 'fp_safety.action_report_fp_incident_recall'):
            self.assertTrue(self.env['ir.actions.report']._render_qweb_html(xmlid, incident.ids)[0])
