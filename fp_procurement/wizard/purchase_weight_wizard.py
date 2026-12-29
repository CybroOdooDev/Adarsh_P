from markupsafe import Markup

from odoo import _, fields, models
from odoo.exceptions import UserError


class PurchaseWeightWizard(models.TransientModel):
    """Asked before receiving goods that weigh more or less than was ordered: is the weight right?"""
    _name = 'purchase.weight.wizard'
    _description = 'Confirm the Weight Before Receiving'

    purchase_id = fields.Many2one('purchase.order', string='Purchase Order', required=True, ondelete='cascade')
    summary = fields.Html(compute='_compute_summary')

    def _compute_summary(self):
        for wizard in self:
            rows = Markup().join(
                Markup('<tr><td>%s</td><td class="text-end">%.2f</td><td class="text-end">%.2f</td>'
                       '<td class="text-end">%+.2f</td></tr>') % (name, ordered, weighed, weighed - ordered)
                for name, ordered, weighed in wizard.purchase_id._fp_weight_differences())
            wizard.summary = Markup(
                '<table class="table table-sm"><thead><tr><th>%s</th><th class="text-end">%s</th>'
                '<th class="text-end">%s</th><th class="text-end">%s</th></tr></thead><tbody>%s</tbody></table>') % (
                    _('Product'), _('Ordered (kg)'), _('Weighed (kg)'), _('Difference (kg)'), rows)

    def action_confirm(self):
        """The weight is right: receive it, and go on to the receipt."""
        self.ensure_one()
        if not self.env.user.has_group('purchase.group_purchase_user'):
            raise UserError(_('Only a purchasing user can confirm the weight. Ask them to use Check Weight on %s.',
                              self.purchase_id.name))
        order = self.purchase_id
        order.check_access('write')
        order._fp_confirm_weight()
        if self.env.user.has_group('stock.group_stock_user'):
            return order.action_fp_receive()
        return {'type': 'ir.actions.client', 'tag': 'soft_reload'}
