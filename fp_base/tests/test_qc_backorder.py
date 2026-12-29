# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from .common import FpCommon


@tagged('post_install', '-at_install')
class TestQcBackorder(FpCommon):
    """A partly received receipt: the received part keeps its check, the rest gets a new one."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.product.tracking = 'none'
        cls.template = cls.env['fp.quality.test.template'].create({
            'name': 'Flour receipt', 'check_type': 'receipt', 'product_id': cls.product.id,
            'auto_create_lot': False, 'blocking': False,
            'line_ids': [(0, 0, {'name': 'Moisture', 'test_type': 'numeric', 'unit': '%'})],
        })
        cls.picking_type = cls.env.ref('stock.picking_type_in')
        cls.env['fp.quality.trigger'].create({
            'name': 'Receipt test', 'picking_type_id': cls.picking_type.id, 'check_type': 'receipt',
            'only_qc_products': False, 'template_id': cls.template.id,
        })

    def _receipt(self, qty):
        picking = self.env['stock.picking'].create({
            'picking_type_id': self.picking_type.id,
            'location_id': self.env.ref('stock.stock_location_suppliers').id,
            'location_dest_id': self.stock_loc.id,
            'move_ids': [(0, 0, {
                'product_id': self.product.id, 'product_uom_qty': qty, 'product_uom': self.product.uom_id.id,
                'location_id': self.env.ref('stock.stock_location_suppliers').id,
                'location_dest_id': self.stock_loc.id,
            })],
        })
        picking.action_confirm()
        return picking

    def test_receipt_creates_one_check(self):
        picking = self._receipt(100)
        check = picking.fp_check_ids
        self.assertEqual(len(check), 1)
        self.assertEqual(check.lot_qty, 100)

    def test_backorder_checks_follow_the_goods(self):
        picking = self._receipt(100)
        check = picking.fp_check_ids
        picking.move_ids.quantity = 60
        picking.move_ids.picked = True
        picking.with_context(skip_backorder=True, picking_ids_not_to_backorder=[])._action_done()
        backorder = self.env['stock.picking'].search([('backorder_id', '=', picking.id)])
        self.assertTrue(backorder, "the missing 40 go to a backorder")
        # the received part keeps its check, now for what was received
        self.assertIn(check, picking.fp_check_ids)
        self.assertEqual(check.lot_qty, 60)
        # the goods still to come get their own check
        new_check = backorder.fp_check_ids
        self.assertEqual(len(new_check), 1)
        self.assertEqual(new_check.lot_qty, 40)
        self.assertNotEqual(new_check, check)
