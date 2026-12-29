# -*- coding: utf-8 -*-
from odoo.exceptions import UserError
from odoo import fields, models


class StockPicking(models.Model):
    _inherit = 'stock.picking'

    fp_check_ids = fields.One2many('fp.quality.check', 'picking_id', string='QC Checks')
    fp_check_count = fields.Integer(compute='_compute_fp_check_count')
    fp_pending_lot_count = fields.Integer(
        string='Lots', compute='_compute_fp_pending_lot_count')

    def _compute_fp_check_count(self):
        """Count the QC checks of the transfer."""
        data = self.env['fp.quality.check'].sudo()._read_group(
            [('picking_id', 'in', self.ids)], ['picking_id'], ['__count'])
        counts = {picking.id: n for picking, n in data}
        for picking in self:
            picking.fp_check_count = counts.get(picking.id, 0)

    def _fp_pending_lots(self):
        """All lots of the transfer; they stay listed after the check is done and the lot released."""
        self.ensure_one()
        # every lot of the receipt stays listed, also after its QC check is done and the lot released
        return self.sudo().move_line_ids.lot_id

    def _compute_fp_pending_lot_count(self):
        """Count the lots of the transfer."""
        for picking in self:
            picking.fp_pending_lot_count = len(picking._fp_pending_lots())

    def action_view_fp_pending_lots(self):
        """Open the lots of the transfer, released ones included."""
        self.ensure_one()
        action = self.env['ir.actions.actions']._for_xml_id('stock.action_production_lot_form')
        action['name'] = self.env._("Lots")
        action['context'] = {}  # no default filter: released lots stay visible here
        action['domain'] = [('id', 'in', self._fp_pending_lots().ids)]
        return action

    def action_confirm(self):
        """Confirm the transfer, then create its quality checks."""
        res = super().action_confirm()
        self._fp_create_quality_checks()
        return res

    def _create_backorder(self, backorder_moves=None):
        """Create the backorder, then give the goods still to receive their own quality checks."""
        backorders = super()._create_backorder(backorder_moves=backorder_moves)
        # a move that went to the backorder whole takes its check along
        for check in self.env['fp.quality.check'].sudo().search(
                [('move_id', 'in', backorders.move_ids.ids)]):
            if check.picking_id != check.move_id.picking_id:
                check.picking_id = check.move_id.picking_id
        # the checks that stay here cover what was actually received
        self.sudo().fp_check_ids.filtered('move_id')._fp_follow_move_quantity()
        backorders._fp_create_quality_checks()
        return backorders

    def _fp_quality_trigger_moves(self):
        """(picking, trigger, move) for every move that needs a QC check and has none yet.

        The latest trigger comes first, so it wins when several triggers match the same product.
        """
        triggers = self.env['fp.quality.trigger'].sudo().search(
            [], order='sequence, id desc')
        found = []
        if not triggers:
            return found
        for picking in self:
            existing = picking.sudo().fp_check_ids.move_id
            for trigger in triggers.filtered(
                    lambda t: t.picking_type_id == picking.picking_type_id
                    and (not t.company_id or t.company_id == picking.company_id)):
                for move in picking.move_ids.filtered(
                        lambda m: m.state != 'cancel' and m not in existing
                        and trigger._matches(m)
                        and trigger._has_tests(m.product_id)):
                    found.append((picking, trigger, move))
                    existing |= move
        return found

    def _fp_ensure_receipt_trigger(self):
        """A receipt template works without further setup: the first receipt of a warehouse that could use one makes
        its trigger point. A trigger that was changed or archived is left alone."""
        Trigger = self.env['fp.quality.trigger'].sudo().with_context(active_test=False)
        for picking_type in self.picking_type_id.filtered(
                lambda t: t.code == 'incoming' and t == t.warehouse_id.in_type_id):
            if Trigger.search_count([('picking_type_id', '=', picking_type.id)], limit=1):
                continue
            if self.env['fp.quality.test.template'].sudo().search_count([
                    ('check_type', '=', 'receipt'), ('line_ids', '!=', False),
                    ('company_id', 'in', (picking_type.company_id.id, False))], limit=1):
                Trigger.create({
                    'name': self.env._("Receipts: %s", picking_type.warehouse_id.name),
                    'picking_type_id': picking_type.id, 'check_type': 'receipt',
                    'only_qc_products': False,  # every product that has a template
                    'company_id': picking_type.company_id.id,
                })

    def _fp_create_quality_checks(self):
        """Create one QC check per matching move from the triggers; the latest trigger wins."""
        self._fp_ensure_receipt_trigger()
        vals_list = []
        lot_moves = self.env['stock.move']
        for picking, trigger, move in self._fp_quality_trigger_moves():
            # blocking / lot creation are managed on the test template
            template = trigger.template_id or self.env['fp.quality.test.template']._find_for(
                move.product_id, trigger.check_type)
            vals = {
                'check_type': trigger.check_type,
                'product_id': move.product_id.id,
                'picking_id': picking.id,
                'move_id': move.id,
                'template_id': trigger.template_id.id,
                'blocking': template.blocking if template else True,
                'lot_qty': move.product_uom_qty,
                'origin': picking.name,
                'company_id': picking.company_id.id,
            }
            vals_list.append(vals)
            if not template or template.auto_create_lot:
                lot_moves |= move
        if vals_list:
            self.env['fp.quality.check'].sudo().create(vals_list)
        lot_moves._fp_create_receipt_lot()
        self.sudo().fp_check_ids._fp_sync_receipt_lots()

    def action_cancel(self):
        """Cancel the transfer and every quality record raised for it."""
        lots = self.sudo().move_line_ids.lot_id | self.sudo().fp_check_ids.lot_ids
        self.sudo().fp_check_ids.filtered(lambda c: c.state != 'cancel').action_cancel()
        result = super().action_cancel()
        # a lot of a cancelled transfer has no stock: do not leave it showing as released
        reason = self.env._("Transfer cancelled.")
        for lot in lots.filtered(lambda l: l.fp_qa_state == 'released'):
            if not lot.quant_ids.filtered(lambda q: q.location_id.usage == 'internal' and q.quantity > 0):
                lot.with_context(fp_reason=reason).fp_qa_state = 'quarantine'
        return result

    def button_validate(self):
        """Validate the transfer after the quality gate allows it, and attach the received lot to the checks.

        A transfer still in Draft is confirmed first, so its quality checks exist before the gate looks.
        """
        draft = self.filtered(lambda p: p.state == 'draft' and p.move_ids)
        if draft:
            draft.action_confirm()
            # keep the checks just created (an error would undo them): show what is pending instead
            blocked = draft.filtered(lambda p: p.sudo().fp_check_ids and not self.env['fp.gate'].check(
                'receipt_validate', p)['passed'])
            if blocked and not self.env.context.get('fp_override_reason'):
                return {
                    'type': 'ir.actions.client', 'tag': 'display_notification',
                    'params': {
                        'type': 'warning', 'sticky': True,
                        'title': self.env._("Quality check required"),
                        'message': self.env._(
                            "%s is confirmed and its quality checks are created. "
                            "Complete them, then validate.", ', '.join(blocked.mapped('name'))),
                        'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'},
                    },
                }
        for picking in self:
            if picking.sudo().fp_check_ids:
                gate = self.env['fp.gate']
                result = gate.check('receipt_validate', picking)
                if not result['passed'] and not self.env.context.get('fp_override_reason'):
                    # show the plain rule messages, without the technical event code
                    raise UserError('\n'.join(f['message'] for f in result['failures']))
                gate.enforce('receipt_validate', picking)
            # attach the received lot to checks created before lots were known
            for check in picking.sudo().fp_check_ids.filtered(lambda c: not c.lot_id):
                lots = check.lot_ids
                if len(lots) == 1:
                    check.lot_id = lots
        return super().button_validate()

    def action_view_fp_checks(self):
        """Open the QC checks of the transfer."""
        self.ensure_one()
        action = self.env['ir.actions.actions']._for_xml_id('fp_base.action_fp_quality_check')
        action['domain'] = [('picking_id', '=', self.id)]
        action['context'] = {'default_picking_id': self.id}
        return action


class StockMove(models.Model):
    _inherit = 'stock.move'

    def _fp_create_receipt_lot(self):
        """Give lot-tracked incoming moves a lot as soon as they are confirmed.

        The lot gets the product's lot status (Quarantine for QC products) and is
        released when its QC check passes.
        """
        for move in self.sudo().filtered(
                lambda m: m.product_id.tracking == 'lot' and m.picking_id
                and m.picking_id.picking_type_code == 'incoming'):
            lines = move.move_line_ids
            if not lines or any(line.lot_id or line.lot_name for line in lines):
                continue
            lot = self.env['stock.lot'].sudo().create({
                'name': self.env['ir.sequence'].sudo().next_by_code('stock.lot.serial') or move.picking_id.name,
                'product_id': move.product_id.id,
                'company_id': move.company_id.id,
            })
            lines.lot_id = lot

