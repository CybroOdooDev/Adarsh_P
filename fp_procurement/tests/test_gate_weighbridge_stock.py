from odoo.exceptions import UserError
from odoo.tests.common import TransactionCase


class TestGateWeighbridgeStock(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.partner = cls.env['res.partner'].create({'name': 'Bridge Vendor'})
        cls.product = cls.env['product.product'].create({'name': 'Raw Material', 'type': 'consu'})
        cls.picking_type_in = cls.env.ref('stock.picking_type_in')
        cls.supplier_loc = cls.env.ref('stock.stock_location_suppliers')
        cls.stock_loc = cls.env.ref('stock.stock_location_stock')

    def test_01_receipt_rule_blocks_and_allows_validation(self):
        picking = self.env['stock.picking'].create({
            'partner_id': self.partner.id,
            'picking_type_id': self.picking_type_in.id,
            'location_id': self.supplier_loc.id,
            'location_dest_id': self.stock_loc.id,
            'move_ids': [(0, 0, {
                'product_id': self.product.id,
                'product_uom_qty': 10.0,
                'location_id': self.supplier_loc.id,
                'location_dest_id': self.stock_loc.id,
            })],
        })
        picking.action_confirm()
        entry = self.env['gate.entry'].create({
            'vehicle_number': 'KA05GG7777',
            'driver_name': 'Driver Receipt',
            'partner_id': self.partner.id,
            'picking_id': picking.id,
        })

        with self.assertRaises(UserError):
            picking.button_validate()

        ticket = self.env['weighbridge.ticket'].create({
            'gate_entry_id': entry.id,
            'gross_weight': 12000.0,
        })
        ticket.action_record_gross_weight()
        ticket.tare_weight = 2000.0
        ticket.action_record_tare_weight()
        ticket.action_validate()

        self.assertEqual(picking.weighbridge_net_weight, 10000.0)
        picking.button_validate()
        self.assertEqual(picking.state, 'done')
