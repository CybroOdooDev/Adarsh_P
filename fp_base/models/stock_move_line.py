# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from markupsafe import Markup

from odoo import api, models
from odoo.exceptions import UserError, ValidationError


class StockMoveLine(models.Model):
    _inherit = 'stock.move.line'

    def _fp_use_action(self):
        """The action a line performs on its lot, or False when it is harmless
        (receipt, production output, inventory, internal transfer)."""
        self.ensure_one()
        if self.location_id.usage != 'internal' or self.location_dest_id.fp_is_blocked:
            return False
        if self.location_dest_id.usage == 'customer' or self.picking_id.picking_type_id.code == 'outgoing':
            return 'deliver'
        if self.location_dest_id.usage == 'production':
            return 'consume'
        return False

    def _fp_check_lot_usable(self):
        if self.env.context.get('fp_rework_consume'):
            return
        for action in ('deliver', 'consume'):
            lines = self.filtered(lambda line: line.lot_id and line._fp_use_action() == action)
            if lines:
                self.env['stock.lot'].fp_assert_usable(lines.lot_id, action)

    def _fp_check_storage_class(self):
        """A location that lists storage classes only accepts products of those classes."""
        for line in self:
            dest = line.location_dest_id
            storage = line.product_id.product_tmpl_id.fp_storage_class_id
            if (dest.usage == 'internal' and not dest.fp_is_blocked and dest.fp_storage_class_ids
                    and storage and storage not in dest.fp_storage_class_ids):
                raise ValidationError(self.env._(
                    "%(product)s needs storage class %(storage)s, but %(location)s only accepts: %(accepted)s.",
                    product=line.product_id.display_name, storage=storage.name,
                    location=dest.display_name, accepted=", ".join(dest.fp_storage_class_ids.mapped('name'))))

    @staticmethod
    def _fp_scope_root(dest, scope):
        """The location a segregation rule looks under, for a move into ``dest``."""
        if scope == 'parent' and dest.location_id.usage == 'internal':
            return dest.location_id
        if scope == 'warehouse' and dest.warehouse_id:
            return dest.warehouse_id.view_location_id
        return dest

    @staticmethod
    def _fp_is_under(location, root):
        return bool(location.parent_path and root.parent_path and location.parent_path.startswith(root.parent_path))

    def _fp_segregation_conflicts(self, action):
        """Messages for every line that would store its product next to a class it must be kept apart from.

        Looks at stock already in place and at the other lines done together with it. A line
        whose product already sits under the rule's scope (a move inside the same room, say)
        changes nothing and is skipped, as are blocked (quarantine) locations, like the
        storage-class check.
        """
        # segregation is physical: look at every rule and all stock, whatever the user may read
        Rule = self.env['fp.storage.segregation.rule'].sudo()
        Quant = self.env['stock.quant'].sudo()
        messages = []
        found = {}  # (root id, class id) -> name of the clashing product, or False
        for line in self:
            dest = line.location_dest_id
            storage = line.product_id.product_tmpl_id.fp_storage_class_id
            if not storage or dest.usage != 'internal' or dest.fp_is_blocked:
                continue
            for rule in Rule._fp_rules_for(storage, line.company_id or self.env.company):
                if rule.action != action:
                    continue
                root = self._fp_scope_root(dest, rule.scope)
                if self._fp_is_under(line.location_id, root):
                    continue
                other = rule._fp_other_class(storage)
                key = (root.id, other.id)
                if key not in found:
                    quant = Quant.search([
                        ('location_id', 'child_of', root.id), ('location_id.usage', '=', 'internal'),
                        ('location_id.fp_is_blocked', '=', False), ('quantity', '>', 0),
                        ('product_id.product_tmpl_id.fp_storage_class_id', '=', other.id),
                    ], limit=1)
                    found[key] = quant.product_id.display_name or False
                clash = found[key]
                if not clash:
                    sibling = (self - line).filtered(
                        lambda l: l.product_id.product_tmpl_id.fp_storage_class_id == other
                        and self._fp_is_under(l.location_dest_id, root) and not l.location_dest_id.fp_is_blocked)
                    clash = sibling[:1].product_id.display_name
                if clash:
                    message = self.env._(
                        "%(product)s (%(storage)s) must be kept apart from %(other_product)s (%(other)s): "
                        "both would be stored in %(where)s.",
                        product=line.product_id.display_name, storage=storage.name,
                        other_product=clash, other=other.name, where=root.display_name)
                    if rule.note:
                        message += " " + rule.note
                    if message not in messages:
                        messages.append(message)
        return messages

    def _fp_check_segregation(self):
        """Run the putaway gate on lines being done; post a note for warn-only rules."""
        lines = self.filtered(lambda l: l.quantity > 0 and l.location_dest_id.usage == 'internal')
        if not lines:
            return
        gate = self.env['fp.gate']
        result = gate.check('putaway', lines)
        if not result['passed'] and not self.env.context.get('fp_override_reason'):
            # show the plain rule messages, without the technical event code
            raise UserError('\n'.join(f['message'] for f in result['failures']))
        gate.enforce('putaway', lines)
        warnings = lines._fp_segregation_conflicts('warn')
        if warnings:
            body = Markup("<br/>").join([self.env._("Storage segregation warning:"), *warnings])
            target = lines.picking_id[:1] or lines.product_id.product_tmpl_id[:1]
            target.message_post(body=body)

    def _action_done(self):
        self._fp_check_segregation()
        return super()._action_done()

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        lines._fp_check_lot_usable()
        lines._fp_check_storage_class()
        return lines

    def write(self, vals):
        result = super().write(vals)
        if vals.keys() & {'lot_id', 'location_id', 'location_dest_id'}:
            self._fp_check_lot_usable()
            self._fp_check_storage_class()
        return result
