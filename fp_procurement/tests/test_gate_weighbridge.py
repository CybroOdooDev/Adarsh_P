from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests.common import TransactionCase


class TestGateWeighbridge(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.partner = cls.env['res.partner'].create({'name': 'Test Vendor'})
        cls.env['vendor.approval'].create({
            'partner_id': cls.partner.id,
            'valid_until': fields.Date.today() + timedelta(days=30),
            'state': 'approved',
        })
        cls.guard_user = cls.env['res.users'].create({
            'name': 'Gate Guard User',
            'login': 'gate_guard_test',
            'group_ids': [(6, 0, [cls.env.ref('fp_procurement.group_gate_guard').id])],
        })
        cls.operator_user = cls.env['res.users'].create({
            'name': 'Weighbridge Operator User',
            'login': 'wb_operator_test',
            'group_ids': [(6, 0, [cls.env.ref('fp_procurement.group_weighbridge_operator').id])],
        })
        cls.manager_user = cls.env['res.users'].create({
            'name': 'Gate Manager User',
            'login': 'gate_manager_test',
            'group_ids': [(6, 0, [cls.env.ref('fp_procurement.group_gate_manager').id])],
        })

    def test_01_vehicle_normalization_and_one_open_entry(self):
        entry = self.env['gate.entry'].create({
            'vehicle_number': ' mh 12 ab 9999 ',
            'driver_name': 'Driver One',
            'partner_id': self.partner.id,
        })
        self.assertEqual(entry.vehicle_number, 'MH12AB9999')
        self.assertNotEqual(entry.name, 'New')

        with self.assertRaises(ValidationError):
            self.env['gate.entry'].create({
                'vehicle_number': 'MH12AB9999',
                'driver_name': 'Driver Two',
                'partner_id': self.partner.id,
            })

        entry.action_refuse_entry(reason='Missing documents')
        self.assertEqual(entry.state, 'refused')

        entry2 = self.env['gate.entry'].create({
            'vehicle_number': 'MH12AB9999',
            'driver_name': 'Driver Two',
            'partner_id': self.partner.id,
        })
        self.assertEqual(entry2.state, 'expected')

    def test_02_exit_datetime_constraint(self):
        now = fields.Datetime.now()
        with self.assertRaises(ValidationError):
            self.env['gate.entry'].create({
                'vehicle_number': 'KA01AA1111',
                'driver_name': 'Driver Exit',
                'partner_id': self.partner.id,
                'entry_datetime': now,
                'exit_datetime': now - timedelta(hours=1),
            })

    def test_03_weighbridge_gross_tare_net(self):
        entry = self.env['gate.entry'].create({
            'vehicle_number': 'GJ01BB2222',
            'driver_name': 'Driver WB',
            'partner_id': self.partner.id,
        })
        if entry._fp_inspection_template().line_ids:
            with self.assertRaisesRegex(UserError, 'Container Inspection'):  # it comes before the weighing
                entry._fp_check_inspection_done()
        entry.inspection_skipped = True
        ticket = self.env['weighbridge.ticket'].create({
            'gate_entry_id': entry.id,
            'gross_weight': 15000.0,
        })
        with self.assertRaises(ValidationError):
            ticket.action_record_weight()  # the empty vehicle is not weighed yet
        ticket.tare_weight = 5000.0
        ticket.action_record_weight()
        self.assertEqual(ticket.state, 'weighed')
        ticket.action_validate()
        self.assertEqual(ticket.state, 'done')
        self.assertEqual(ticket.gross_weight, 15000.0)
        self.assertEqual(ticket.tare_weight, 5000.0)
        self.assertEqual(ticket.net_weight, 10000.0)
        self.assertEqual(entry.latest_net_weight, 10000.0)

    def test_04_weight_validations_and_reweigh_reopen(self):
        entry = self.env['gate.entry'].create({
            'vehicle_number': 'TN09CC3333',
            'driver_name': 'Driver Val',
            'partner_id': self.partner.id,
            'inspection_skipped': True,
        })
        ticket = self.env['weighbridge.ticket'].create({
            'gate_entry_id': entry.id,
            'gross_weight': 5000.0,
        })
        with self.assertRaises(ValidationError):
            ticket.tare_weight = 6000.0
            ticket.action_record_weight()

        ticket.tare_weight = 4000.0
        ticket.action_record_weight()
        ticket.action_validate()

        with self.assertRaises(UserError):
            ticket.gross_weight = 5500.0

        with self.assertRaises(AccessError):
            ticket.with_user(self.operator_user).action_reopen(reason='Operator cannot reopen')

        ticket.with_user(self.manager_user).action_reopen(reason='Manager correction')
        self.assertEqual(ticket.state, 'weighed')

        ticket.action_reweigh(reason='Scale drift')
        self.assertEqual(ticket.state, 'draft')
        self.assertEqual(ticket.reweigh_count, 1)
        self.assertEqual(ticket.tare_weight, 0.0)

    def test_05_inward_exit_block_and_manager_override(self):
        entry = self.env['gate.entry'].with_user(self.guard_user).create({
            'vehicle_number': 'DL01DD4444',
            'driver_name': 'Driver Inward',
            'partner_id': self.partner.id,
            'entry_datetime': fields.Datetime.now() - timedelta(minutes=10),
        })
        entry.action_mark_entered()
        entry.entry_datetime = fields.Datetime.now() - timedelta(minutes=10)
        with self.assertRaises(UserError):
            entry.with_user(self.guard_user).action_mark_exited()

        entry.with_user(self.manager_user).action_mark_exited(override_reason='Emergency exit')
        self.assertEqual(entry.state, 'exited')

    def test_06_access_rights(self):
        entry = self.env['gate.entry'].with_user(self.guard_user).create({
            'vehicle_number': 'AP01EE5555',
            'driver_name': 'Driver ACL',
            'partner_id': self.partner.id,
            'inspection_skipped': True,  # this test is about access rights, not the vehicle inspection
        })
        with self.assertRaises(AccessError):
            entry.with_user(self.guard_user).unlink()

        with self.assertRaises(AccessError):
            self.env['weighbridge.ticket'].with_user(self.guard_user).create({
                'gate_entry_id': entry.id,
            })

        ticket = self.env['weighbridge.ticket'].with_user(self.operator_user).create({
            'gate_entry_id': entry.id,
        })
        with self.assertRaises(AccessError):
            ticket.with_user(self.operator_user).unlink()

    def test_08_gate_entry_is_optional(self):
        def entry(number):
            return self.env['gate.entry'].create({
                'vehicle_number': number, 'driver_name': 'Near Farm', 'partner_id': self.partner.id})

        def menus():
            loaded = self.env['ir.ui.menu'].load_web_menus(False)
            return [self.env.ref(f'fp_procurement.{name}').id in loaded
                    for name in ('menu_gate_entry', 'menu_weighbridge_ticket')]

        company = self.env.company
        product = self.env['product.product'].create({'name': 'Farm Milk'})
        order = self.env['purchase.order'].create({
            'partner_id': self.partner.id,
            'order_line': [(0, 0, {'product_id': product.id, 'product_qty': 1, 'price_unit': 1})]})
        self.assertTrue(company.fp_gate_entry_enabled)  # on by default
        self.assertTrue(order._fp_receive_blockers())
        self.assertEqual(menus(), [True, True])
        inspected = entry('MH08AA0001')
        inspected.action_mark_entered()
        self.assertTrue(inspected.inspection_ids)
        with self.assertRaises(UserError):  # an entry and its inspection are still open
            company.fp_gate_entry_enabled = False
        inspected.inspection_ids.action_cancel()
        with self.assertRaises(UserError):  # the entry is still open
            company.fp_gate_entry_enabled = False
        inspected.action_cancel()

        company.fp_gate_entry_enabled = False
        self.assertEqual(menus(), [False, False])
        self.assertFalse(order._fp_receive_blockers())  # no gate entry needed
        with self.assertRaises(UserError):
            order.action_create_gate_entry()
        with self.assertRaises(UserError):
            entry('MH08AA0002')
        with self.assertRaises(UserError):
            self.env['weighbridge.ticket'].create({'gate_entry_id': inspected.id})
        dashboard = self.env['fp.procurement.dashboard'].get_data()
        self.assertFalse(dashboard['can_gate'] or dashboard['gate'])
        records = [self.env.ref(f'fp_procurement.{name}') for name in (
            'hold_reason_vehicle_inspection_failed', 'qc_param_vehicle_seal', 'qc_template_vehicle_container')]
        self.assertFalse(any(record.active for record in records))
        for model, field in (('fp.quality.spec', 'spec_type'), ('fp.quality.test.template', 'check_type')):
            self.assertNotIn('vehicle', dict(self.env[model].fields_get([field])[field]['selection']))
        for view_type in ('list', 'form', 'search'):
            self.env['fp.qc.parameter'].get_view(view_type=view_type)

        company.fp_gate_entry_enabled = True
        self.assertEqual(menus(), [True, True])
        self.assertTrue(all(record.active for record in records))
        self.assertTrue(order._fp_receive_blockers())
        self.assertTrue(entry('MH08AA0002'))

    def test_07_arrival_hooks_defaults(self):
        entry = self.env['gate.entry'].create({
            'vehicle_number': 'MH01FF6666',
            'driver_name': 'Driver Hooks',
            'partner_id': self.partner.id,
        })
        hooks = self.env['arrival.hooks']
        audit = hooks.log_change(entry, 'state', 'expected', 'entered', 'Test audit')
        self.assertTrue(audit.exists())
        with self.assertRaises(UserError):
            audit.write({'reason': 'Tampered'})
        with self.assertRaises(UserError):
            audit.unlink()

        entry.action_create_inspection()
        inspection = entry.inspection_ids
        self.assertEqual(len(inspection.line_ids), 7)
        inspection.line_ids.write({'result_select': 'pass'})
        inspection.line_ids[0].result_select = 'fail'  # broken seal
        inspection.action_validate()
        self.assertEqual(inspection.state, 'fail')
        self.assertTrue(entry.on_hold)
        self.assertTrue(inspection.ncr_id)  # the base NCR, raised through the hold reason
        self.assertTrue(inspection.hold_ids)
        self.assertFalse(entry.ncr_ids)  # no second, arrival NCR

        wizard = self.env['arrival.signature.wizard'].create({
            'res_model': 'gate.entry',
            'res_id': entry.id,
            'meaning': 'Test signature',
            'password': 'wrong_password',
        })
        with self.assertRaises(UserError):
            wizard.action_sign()

        unapproved_partner = self.env['res.partner'].create({'name': 'Unapproved Vendor'})
        self.assertFalse(hooks.check_supplier_approved(unapproved_partner))
        self.assertTrue(hooks.check_supplier_approved(self.partner))
