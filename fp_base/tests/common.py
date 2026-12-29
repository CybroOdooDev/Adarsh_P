# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo.tests import TransactionCase


class FpCommon(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.qa_user = cls.env['res.users'].create({
            'name': 'QA', 'login': 'fp_qa', 'email': 'qa@example.com',
            'group_ids': [(6, 0, [cls.env.ref('fp_base.group_fp_manager').id, cls.env.ref('stock.group_stock_manager').id])],
        })
        cls.qc_user = cls.env['res.users'].create({
            'name': 'QC', 'login': 'fp_qc', 'email': 'qc@example.com',
            'group_ids': [(6, 0, [cls.env.ref('fp_base.group_fp_user').id, cls.env.ref('stock.group_stock_user').id])],
        })
        cls.pm_user = cls.env['res.users'].create({
            'name': 'PM', 'login': 'fp_pm', 'email': 'pm@example.com',
            'group_ids': [(6, 0, [cls.env.ref('fp_base.group_fp_user').id, cls.env.ref('stock.group_stock_user').id])],
        })
        cls.product = cls.env['product.product'].create({
            'name': 'Flour', 'is_storable': True, 'tracking': 'lot', 'fp_is_food': True,
            'default_code': 'FLOUR',
        })
        cls.stock_loc = cls.env.ref('stock.stock_location_stock')
        cls.customer_loc = cls.env.ref('stock.stock_location_customers')
        cls.lot = cls.env['stock.lot'].create({
            'name': 'L1', 'product_id': cls.product.id, 'company_id': cls.company.id,
        })

    def _stock_lot(self, lot, qty=10.0):
        self.env['stock.quant']._update_available_quantity(self.product, self.stock_loc, qty, lot_id=lot)

    def _delivery_move(self, lot, qty=1.0):
        picking = self.env['stock.picking'].create({
            'picking_type_id': self.env.ref('stock.picking_type_out').id,
            'location_id': self.stock_loc.id,
            'location_dest_id': self.customer_loc.id,
        })
        move = self.env['stock.move'].create({
            'product_id': self.product.id, 'product_uom_qty': qty, 'product_uom': self.product.uom_id.id,
            'location_id': self.stock_loc.id, 'location_dest_id': self.customer_loc.id,
            'picking_id': picking.id,
        })
        return picking, move
