# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import FpCommon


@tagged('post_install', '-at_install')
class TestHoldAndLot(FpCommon):

    def test_new_food_lot_is_quarantine_and_non_food_released(self):
        self.assertEqual(self.lot.fp_status, 'quarantine')
        plain = self.env['product.product'].create({'name': 'Box', 'is_storable': True, 'tracking': 'lot'})
        lot = self.env['stock.lot'].create({'name': 'B1', 'product_id': plain.id, 'company_id': self.company.id})
        self.assertEqual(lot.fp_status, 'released')

    def test_release_needs_qa_manager_and_reason(self):
        with self.assertRaises(UserError):
            self.lot.with_user(self.qc_user).action_fp_release('ok')
        with self.assertRaises(UserError):
            self.lot.with_user(self.qa_user).action_fp_release('')
        self.lot.with_user(self.qa_user).action_fp_release('Checks passed')
        self.assertEqual(self.lot.fp_status, 'released')
        log = self.env['fp.audit.log'].search([('res_model', '=', 'stock.lot'), ('res_id', '=', self.lot.id)])
        self.assertEqual(log.kind, 'transition')
        self.assertEqual(log.reason, 'Checks passed')

    def test_status_cannot_be_written_by_hand(self):
        with self.assertRaises(UserError):
            self.lot.with_user(self.pm_user).write({'fp_qa_state': 'released'})

    def test_holds_stack_and_block_use(self):
        self.lot.action_fp_release('ok')
        self._stock_lot(self.lot)
        h1 = self.env['fp.hold'].create_hold(self.lot, 'qc_failed', 'fp_quality', 'Failed')
        h2 = self.env['fp.hold'].create_hold(self.lot, 'ageing', 'fp_production', release_date='2999-01-01 00:00:00')
        self.assertEqual(self.lot.fp_status, 'on_hold')
        self.assertEqual(self.lot.fp_open_hold_count, 2)
        picking, move = self._delivery_move(self.lot)
        move._action_confirm()
        move._action_assign()
        self.assertEqual(move.quantity, 0, "an on-hold lot must not be reserved")
        with self.assertRaises(UserError):
            self.env['stock.move.line'].create({
                'move_id': move.id, 'product_id': self.product.id, 'lot_id': self.lot.id, 'quantity': 1,
                'location_id': self.stock_loc.id, 'location_dest_id': self.customer_loc.id,
            })
        with self.assertRaises(UserError):
            self.env['stock.lot'].fp_assert_usable(self.lot, 'invoice')
        h1.with_user(self.qa_user).action_close('release', 'Retested')
        self.assertEqual(self.lot.fp_status, 'on_hold', "one hold is still open")
        h2.with_user(self.qa_user).action_close('release', 'Period over')
        self.assertEqual(self.lot.fp_status, 'released')
        self.env['stock.lot'].fp_assert_usable(self.lot, 'invoice')

    def test_hold_with_ncr_and_close_rights(self):
        hold = self.env['fp.hold'].create_hold(self.lot, 'ccp_deviation', 'fp_safety', 'Pasteuriser low')
        self.assertTrue(hold.ncr_id, "a CCP deviation opens an NCR")
        self.assertEqual(hold.ncr_id.hold_id, hold)
        ageing = self.env['fp.hold'].create_hold(self.lot, 'ageing', 'fp_production', release_date='2999-01-01 00:00:00')
        self.assertFalse(ageing.ncr_id)
        with self.assertRaises(UserError):
            hold.with_user(self.pm_user).action_close('release', 'no right')
        hold.with_user(self.qa_user).action_close('reject', 'Unsafe')
        self.assertEqual(self.lot.fp_status, 'rejected')

    def test_override_by_qa_is_logged(self):
        self.lot.action_fp_release('ok')
        self.env['fp.hold'].create_hold(self.lot, 'qc_failed', 'fp_quality', 'Failed')
        lots = self.env['stock.lot'].with_user(self.qa_user)
        with self.assertRaises(UserError):
            lots.with_context(fp_override_reason='Urgent').fp_assert_usable(self.lot, 'deliver') if False else \
                self.env['stock.lot'].with_user(self.qc_user).with_context(fp_override_reason='Urgent').fp_assert_usable(self.lot, 'deliver')
        lots.with_context(fp_override_reason='Urgent').fp_assert_usable(self.lot, 'deliver')
        override = self.env['fp.override'].search([('res_id', '=', self.lot.id)])
        self.assertEqual(override.reason, 'Urgent')
        self.assertEqual(override.user_id, self.qa_user)

    def test_delivery_of_released_lot_works(self):
        self.lot.action_fp_release('ok')
        self._stock_lot(self.lot)
        picking, move = self._delivery_move(self.lot)
        picking.action_confirm()
        picking.action_assign()
        self.assertEqual(move.quantity, 1.0)
        for line in move.move_line_ids:
            line.picked = True
        picking.button_validate()
        self.assertEqual(picking.state, 'done')

    def test_hold_released_by_date(self):
        self.lot.action_fp_release('ok')
        hold = self.env['fp.hold'].create_hold(self.lot, 'ageing', 'fp_production', release_date='2000-01-01 00:00:00')
        self.assertEqual(self.lot.fp_status, 'on_hold')
        self.env['fp.hold']._cron_release_due_holds()
        self.assertEqual(hold.state, 'closed')
        self.assertEqual(self.lot.fp_status, 'released')

    def test_lot_opens_its_open_hold(self):
        hold = self.env['fp.hold'].create_hold(self.lot, 'manual', 'fp_base', 'x')
        action = self.lot.action_fp_open_holds()
        self.assertEqual(action['res_id'], hold.id)
        self.assertEqual(action['res_model'], 'fp.hold')

    def test_hold_from_form_alerts_managers(self):
        reason = self.env['fp.hold.reason'].search([('code', '=', 'manual')], limit=1)
        hold = self.env['fp.hold'].with_user(self.qa_user).create({'lot_id': self.lot.id, 'reason_id': reason.id})
        activity = self.env['mail.activity'].search([
            ('res_model', '=', 'fp.hold'), ('res_id', '=', hold.id), ('user_id', '=', self.qa_user.id)])
        self.assertTrue(activity, "the manager gets a to-do for a hold raised from the form")
        notification = self.env['mail.notification'].search([
            ('res_partner_id', '=', self.qa_user.partner_id.id), ('mail_message_id.res_id', '=', hold.id),
            ('mail_message_id.model', '=', 'fp.hold')])
        self.assertTrue(notification, "and a message in the inbox")

    def test_only_released_lots_are_on_hand(self):
        product = self.product.with_user(self.qc_user)
        other = self.env['stock.lot'].create({'name': 'L2', 'product_id': self.product.id, 'company_id': self.company.id})
        other.action_fp_release('ok')
        self._stock_lot(self.lot, 10)  # in Quarantine
        self._stock_lot(other, 4)

        def quantities():
            self.env.invalidate_all()
            return product.qty_available, product.free_qty, product.virtual_available, product.fp_unreleased_qty

        self.assertEqual(quantities(), (4.0, 4.0, 14.0, 10.0))
        self.assertEqual(self.product.product_tmpl_id.qty_available, 4.0)
        found = self.env['product.product'].search([('qty_available', '>', 4), ('id', '=', product.id)])
        self.assertFalse(found)
        # the stock value counts all of it
        company = self.company.partner_id.id
        valued = product.with_context(location=self.stock_loc.ids, owners=[False, company], strict=True)
        self.assertEqual(valued.qty_available, 14.0)

        self.lot.action_fp_release('passed')
        self.assertEqual(quantities(), (14.0, 14.0, 14.0, 0.0))
        self.lot.action_fp_reject('bad')
        self.assertEqual(quantities()[0], 4.0)
        self.assertEqual(self.env['stock.lot'].search(product.action_fp_unreleased_lots()['domain']), self.lot)
        # stock without a lot counts
        self.env['stock.quant']._update_available_quantity(self.product, self.stock_loc, 1.0)
        self.assertEqual(quantities()[0], 5.0)
        self.env['stock.quant']._update_available_quantity(self.product, self.stock_loc, -1.0)
        # not food: the lot status plays no part
        self.product.fp_is_food = False
        self.assertEqual(quantities(), (14.0, 14.0, 14.0, 0.0))

    def test_manager_releases_without_inventory_rights(self):
        manager = self.env['res.users'].create({
            'name': 'FPM', 'login': 'fp_only_manager', 'group_ids': [(6, 0, [self.env.ref('fp_base.group_fp_manager').id])]})
        with self.assertRaises(UserError):
            self.lot.with_user(self.qc_user).action_fp_release('ok')
        self.lot.with_user(manager).action_fp_release('ok')
        self.assertEqual(self.lot.fp_status, 'released')
        self.lot.with_user(manager).action_fp_reject('bad')
        self.assertEqual(self.lot.fp_status, 'rejected')
