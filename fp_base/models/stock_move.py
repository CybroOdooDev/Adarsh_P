# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import models


class StockMove(models.Model):
    _inherit = 'stock.move'

    def _fp_reserve_blocked(self):
        """Moves that use stock (deliver, consume) must not reserve unreleased lots.
        Internal transfers and returns may still move held stock."""
        self.ensure_one()
        return self.location_dest_id.usage in ('customer', 'production') or self.picking_type_id.code == 'outgoing'

    def _action_assign(self, force_qty=False):
        blocking = self.filtered(lambda move: move._fp_reserve_blocked())
        other = self - blocking
        res = None
        if blocking:
            res = super(StockMove, blocking.with_context(fp_exclude_unreleased=True))._action_assign(force_qty)
        if other:
            res = super(StockMove, other)._action_assign(force_qty)
        return res

    def _update_reserved_quantity(self, need, location_id, lot_id=None, package_id=None, owner_id=None, strict=True):
        move = self.with_context(fp_exclude_unreleased=self._fp_reserve_blocked()) if len(self) == 1 else self
        return super(StockMove, move)._update_reserved_quantity(need, location_id, lot_id, package_id, owner_id, strict)

    def _action_done(self, cancel_backorder=False):
        self.move_line_ids._fp_check_lot_usable()
        return super()._action_done(cancel_backorder=cancel_backorder)
