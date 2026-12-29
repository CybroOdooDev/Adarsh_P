# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo.exceptions import UserError, ValidationError
from odoo.tests import tagged

from .common import FpCommon


@tagged('post_install', '-at_install', 'fp_base')
class TestStorageLocations(FpCommon):

    def _line(self, location):
        picking = self.env['stock.picking'].create({
            'picking_type_id': self.env.ref('stock.picking_type_internal').id,
            'location_id': self.stock_loc.id, 'location_dest_id': location.id,
        })
        move = self.env['stock.move'].create({
            'product_id': self.product.id, 'product_uom_qty': 1, 'product_uom': self.product.uom_id.id,
            'location_id': self.stock_loc.id, 'location_dest_id': location.id, 'picking_id': picking.id,
        })
        return self.env['stock.move.line'].create({
            'move_id': move.id, 'picking_id': picking.id, 'product_id': self.product.id,
            'location_id': self.stock_loc.id, 'location_dest_id': location.id, 'quantity': 1,
            'lot_id': self.lot.id,
        })

    def test_location_restricts_storage_class(self):
        dry = self.env.ref('fp_base.storage_dry')
        frozen = self.env.ref('fp_base.storage_frozen')
        self.product.product_tmpl_id.fp_storage_class_id = dry
        freezer = self.env['stock.location'].create({
            'name': 'Freezer', 'usage': 'internal', 'location_id': self.stock_loc.id,
            'fp_storage_class_ids': [(6, 0, frozen.ids)],
        })
        self.assertIn(freezer, frozen.location_ids)
        with self.assertRaises(ValidationError):
            self._line(freezer)
        freezer.fp_storage_class_ids = dry
        self._line(freezer)

    def test_unrestricted_location_accepts_any(self):
        self.product.product_tmpl_id.fp_storage_class_id = self.env.ref('fp_base.storage_dry')
        self._line(self.stock_loc)


@tagged('post_install', '-at_install', 'fp_base')
class TestStorageSegregation(FpCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Rule = cls.env['fp.storage.segregation.rule']
        # start from an empty matrix so the shipped default rules do not interfere
        cls.Rule.search([]).action_archive()
        cls.nuts = cls.env.ref('fp_base.storage_allergen_segregated')
        cls.ambient = cls.env.ref('fp_base.storage_ambient')
        cls.supplier_loc = cls.env.ref('stock.stock_location_suppliers')
        cls.room = cls.env['stock.location'].create({
            'name': 'Dry Room', 'usage': 'internal', 'location_id': cls.stock_loc.id})
        cls.bin_1 = cls.env['stock.location'].create({
            'name': 'Bin 1', 'usage': 'internal', 'location_id': cls.room.id})
        cls.bin_2 = cls.env['stock.location'].create({
            'name': 'Bin 2', 'usage': 'internal', 'location_id': cls.room.id})
        cls.peanuts = cls.env['product.product'].create({
            'name': 'Peanuts', 'is_storable': True, 'fp_storage_class_id': cls.nuts.id})
        cls.rice = cls.env['product.product'].create({
            'name': 'Rice', 'is_storable': True, 'fp_storage_class_id': cls.ambient.id})

    def _rule(self, **vals):
        return self.Rule.create({'class_a_id': self.nuts.id, 'class_b_id': self.ambient.id, **vals})

    def _store(self, product, location, qty=5.0):
        self.env['stock.quant']._update_available_quantity(product, location, qty)

    def _transfer(self, moves, source=None):
        """Validate one internal transfer; ``moves`` is a list of (product, destination)."""
        source = source or self.supplier_loc
        picking = self.env['stock.picking'].create({
            'picking_type_id': self.env.ref('stock.picking_type_internal').id,
            'location_id': source.id, 'location_dest_id': moves[0][1].id,
        })
        for product, dest in moves:
            self.env['stock.move'].create({
                'product_id': product.id, 'product_uom_qty': 1, 'product_uom': product.uom_id.id,
                'location_id': source.id, 'location_dest_id': dest.id, 'picking_id': picking.id,
            })
        picking.action_confirm()
        picking.action_assign()
        for move in picking.move_ids:
            move.quantity = 1
            move.picked = True
            move.move_line_ids.location_dest_id = move.location_dest_id
        picking.button_validate()
        return picking

    def test_block_same_location(self):
        self._rule()
        self._store(self.peanuts, self.bin_1)
        with self.assertRaisesRegex(UserError, 'Rice .* must be kept apart from Peanuts'):
            self._transfer([(self.rice, self.bin_1)])
        # another bin is fine with a location-scoped rule
        picking = self._transfer([(self.rice, self.bin_2)])
        self.assertEqual(picking.state, 'done')

    def test_rule_is_symmetric(self):
        self._rule()
        self._store(self.rice, self.bin_1)
        with self.assertRaises(UserError):
            self._transfer([(self.peanuts, self.bin_1)])

    def test_room_scope(self):
        self._rule(scope='parent')
        self._store(self.peanuts, self.bin_1)
        with self.assertRaisesRegex(UserError, 'Dry Room'):
            self._transfer([(self.rice, self.bin_2)])

    def test_same_transfer(self):
        self._rule()
        with self.assertRaises(UserError):
            self._transfer([(self.rice, self.bin_1), (self.peanuts, self.bin_1)])

    def test_warn_posts_note(self):
        self._rule(action='warn', note='Nut dust.')
        self._store(self.peanuts, self.bin_1)
        picking = self._transfer([(self.rice, self.bin_1)])
        self.assertEqual(picking.state, 'done')
        self.assertTrue(any('Nut dust.' in body for body in picking.message_ids.mapped('body')))

    def test_blocked_location_and_archived_rule_ignored(self):
        rule = self._rule()
        self._store(self.peanuts, self.bin_1)
        self.bin_1.fp_is_blocked = True
        self.assertEqual(self._transfer([(self.rice, self.bin_1)]).state, 'done')
        self.bin_1.fp_is_blocked = False
        rule.action_archive()
        self.assertEqual(self._transfer([(self.rice, self.bin_1)]).state, 'done')

    def test_move_within_scope_allowed(self):
        """Moving stock inside the room it already sits in does not create a new contact."""
        self._rule(scope='parent')
        self._store(self.peanuts, self.bin_1)
        self._store(self.rice, self.bin_2)
        self.assertEqual(self._transfer([(self.rice, self.bin_1)], source=self.bin_2).state, 'done')

    def test_manager_override_logged(self):
        self._rule()
        self._store(self.peanuts, self.bin_1)
        with self.assertRaises(UserError):
            self._transfer([(self.rice, self.bin_1)])
        before = self.env['fp.override'].search_count([('event', '=', 'putaway')])
        self.env = self.env(user=self.qa_user, context=dict(self.env.context, fp_override_reason='Sealed tubs'))
        self.assertEqual(self._transfer([(self.rice, self.bin_1)]).state, 'done')
        self.assertEqual(self.env['fp.override'].search_count([('event', '=', 'putaway')]), before + 1)

    def test_duplicate_pair_refused(self):
        self._rule()
        with self.assertRaises(ValidationError):
            self.Rule.create({'class_a_id': self.ambient.id, 'class_b_id': self.nuts.id})
        self.assertIn(self._rule(scope='warehouse'), self.nuts.segregation_rule_ids)
