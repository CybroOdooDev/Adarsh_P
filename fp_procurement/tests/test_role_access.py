# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestRoleAccess(TransactionCase):

    def _user(self, login, groups):
        return new_test_user(self.env, login, groups=groups)

    def _domain(self, user, model, mode):
        return self.env['ir.rule'].with_user(user)._compute_domain(model, mode)

    def test_gate_roles_read_purchase_orders(self):
        for role in ('group_gate_guard', 'group_weighbridge_operator'):
            user = self._user(f'role_{role}', f'fp_procurement.{role}')
            for model in ('purchase.order', 'purchase.order.line'):
                self.env[model].with_user(user).check_access('read')
                with self.assertRaises(AccessError):
                    self.env[model].with_user(user).check_access('write')

    def test_gate_guard_records_gate_checks_only(self):
        guard = self._user('role_guard', 'fp_procurement.group_gate_guard')
        Check = self.env['fp.quality.check'].with_user(guard)
        Check.check_access('create')
        self.assertIn('gate_entry_id', str(self._domain(guard, 'fp.quality.check', 'write')))
        self.assertNotIn('gate_entry_id', str(self._domain(guard, 'fp.quality.check', 'read')))
        # an analyst who also works at the gate is not limited to its checks
        both = self._user('role_both', 'fp_procurement.group_gate_guard,fp_base.group_fp_qc')
        checks = self.env['fp.quality.check'].search([])
        self.assertEqual(len(checks.with_user(both)._filtered_access('write')),
                         len(checks.with_user(both)._filtered_access('read')))

    def test_analyst_reads_stock(self):
        analyst = self._user('role_qc', 'fp_base.group_fp_qc')
        for model in ('stock.lot', 'stock.picking', 'stock.move', 'stock.move.line'):
            self.env[model].with_user(analyst).check_access('read')

    def test_supervisor_is_not_limited_to_assigned_centres(self):
        clerk = self._user('role_clerk', 'fp_procurement.group_collection_clerk')
        supervisor = self._user('role_supervisor', 'fp_procurement.group_collection_supervisor')
        centre = self.env['fp.collection.centre'].create({
            'name': 'Role Centre', 'code': 'RC', 'warehouse_id': self.env['stock.warehouse'].search([], limit=1).id})
        farmer = self.env['res.partner'].create({
            'name': 'Role Farmer', 'is_farmer': True, 'collection_centre_id': centre.id})
        farmer.action_farmer_activate()
        product = self.env['product.product'].create({
            'name': 'Role Milk', 'is_storable': True, 'purchase_ok': True, 'fp_farmer_collectable': True,
            'standard_price': 1.0})
        collection = self.env['fp.farmer.collection'].create({
            'shift_id': self.env.ref('fp_procurement.collection_shift_morning').id, 'centre_id': centre.id,
            'farmer_id': farmer.id, 'product_id': product.id, 'quantity': 5})
        self.assertTrue(collection.with_user(supervisor).has_access('write'))
        self.assertFalse(collection.with_user(clerk).has_access('read'))
