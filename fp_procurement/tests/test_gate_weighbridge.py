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
        ticket = self.env['weighbridge.ticket'].create({
            'gate_entry_id': entry.id,
            'gross_weight': 15000.0,
        })
        ticket.action_record_gross_weight()
        self.assertEqual(ticket.state, 'gross_weight')
        ticket.tare_weight = 5000.0
        ticket.action_record_tare_weight()
        self.assertEqual(ticket.state, 'tare_weight')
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
        })
        ticket = self.env['weighbridge.ticket'].create({
            'gate_entry_id': entry.id,
            'gross_weight': 5000.0,
        })
        ticket.action_record_gross_weight()
        with self.assertRaises(ValidationError):
            ticket.tare_weight = 6000.0
            ticket.action_record_tare_weight()

        ticket.tare_weight = 4000.0
        ticket.action_record_tare_weight()
        ticket.action_validate()

        with self.assertRaises(UserError):
            ticket.gross_weight = 5500.0

        with self.assertRaises(AccessError):
            ticket.with_user(self.operator_user).action_reopen(reason='Operator cannot reopen')

        ticket.with_user(self.manager_user).action_reopen(reason='Manager correction')
        self.assertEqual(ticket.state, 'tare_weight')

        ticket.action_reweigh(reason='Scale drift')
        self.assertEqual(ticket.state, 'gross_weight')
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

        inspection = self.env['vehicle.inspection'].create({
            'gate_entry_id': entry.id,
            'inspection_notes': 'Broken seal',
        })
        inspection.action_fail()
        self.assertTrue(entry.on_hold)
        self.assertTrue(entry.ncr_ids)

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
