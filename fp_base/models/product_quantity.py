# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.fields import Domain


class ProductProduct(models.Model):
    """Food that is not released yet (Quarantine, On Hold, Rejected) is in the building, but it is no usable stock:
    On Hand and Free to Use leave it out until its lot is released. It stays in the forecast, so nothing is ordered
    twice, and in the stock value, because it was received and is owned."""
    _inherit = 'product.product'

    fp_unreleased_qty = fields.Float(
        string='Not Released', digits='Product Unit', compute='_compute_fp_unreleased_qty', compute_sudo=False,
        help='In the building, but in lots that are in Quarantine, On Hold or Rejected. Not part of On Hand.')

    def _fp_released_quants_only(self):
        """Not for the stock value (stock_account asks for given owners in the valued locations) nor for a date in
        the past, of which the lot status is not known."""
        context = self.env.context
        if 'owners' in context and 'location' in context:
            return False
        to_date = context.get('to_date')
        if to_date:
            if isinstance(to_date, str) and len(to_date) == 10:
                to_date = fields.Datetime.to_datetime(to_date).replace(hour=23, minute=59, second=59)
            else:
                to_date = fields.Datetime.to_datetime(to_date)
        return not (to_date and to_date < fields.Datetime.now())

    def _get_domain_locations(self):
        domain_quant, *others = super()._get_domain_locations()
        if self.env.context.get('fp_released_only'):
            domain_quant = Domain(domain_quant) & Domain('lot_id', 'not in', self._fp_unreleased_lots())
        return (domain_quant, *others)

    def _fp_unreleased_lots(self):
        """The food lots that are not released, as a subquery. Whoever may see the quantity need not read lots."""
        return self.env['stock.lot'].sudo()._search([
            ('fp_status', '!=', 'released'), ('product_id.product_tmpl_id.fp_is_food', '=', True)])

    def _fp_unreleased_by_product(self):
        """{product id: quantity in lots that are not released}, in the locations of the context."""
        products = self._origin.filtered('fp_is_food')
        if not products:
            return {}
        domain = Domain(products._get_domain_locations()[0]) & Domain('product_id', 'in', products.ids) \
            & Domain('lot_id', 'in', products._fp_unreleased_lots())
        return {product.id: quantity for product, quantity in self.env['stock.quant'].with_context(
            active_test=False)._read_group(domain, ['product_id'], ['quantity:sum']) if quantity}

    @api.depends('stock_quant_ids.lot_id.fp_status', 'fp_is_food')
    def _compute_quantities(self):
        return super()._compute_quantities()

    def _compute_quantities_dict(self, lot_id, owner_id, package_id, from_date=False, to_date=False):
        res = super()._compute_quantities_dict(lot_id, owner_id, package_id, from_date=from_date, to_date=to_date)
        if self.env.context.get('fp_released_only') or not self._fp_released_quants_only():
            return res
        unreleased = self._fp_unreleased_by_product()
        products = self.filtered(lambda p: p._origin.id in unreleased)
        if products:
            released = products.with_context(fp_released_only=True)._compute_quantities_dict(
                lot_id, owner_id, package_id, from_date=from_date, to_date=to_date)
            for product in products:
                res[product.id].update({name: released[product.id][name] for name in ('qty_available', 'free_qty')})
        return res

    def _search_field_by_quants(self, *args, **kwargs):
        if self._fp_released_quants_only():
            self = self.with_context(fp_released_only=True)
        return super()._search_field_by_quants(*args, **kwargs)

    @api.depends('stock_quant_ids.quantity', 'stock_quant_ids.lot_id.fp_status', 'fp_is_food')
    @api.depends_context('location', 'warehouse_id', 'allowed_company_ids')
    def _compute_fp_unreleased_qty(self):
        quantities = self._fp_unreleased_by_product()
        for product in self:
            product.fp_unreleased_qty = quantities.get(product._origin.id, 0.0)

    def action_fp_unreleased_lots(self):
        return self.product_tmpl_id._fp_unreleased_lots_action([('product_id', 'in', self.ids)])


class ProductTemplate(models.Model):
    _inherit = 'product.template'

    fp_unreleased_qty = fields.Float(
        string='Not Released', digits='Product Unit', compute='_compute_fp_unreleased_qty', compute_sudo=False,
        help='In the building, but in lots that are in Quarantine, On Hold or Rejected. Not part of On Hand.')

    @api.depends('product_variant_ids.fp_unreleased_qty')
    @api.depends_context('location', 'warehouse_id', 'allowed_company_ids')
    def _compute_fp_unreleased_qty(self):
        for template in self:
            template.fp_unreleased_qty = sum(template.product_variant_ids.mapped('fp_unreleased_qty'))

    def action_fp_unreleased_lots(self):
        return self._fp_unreleased_lots_action([('product_id.product_tmpl_id', 'in', self.ids)])

    def _fp_unreleased_lots_action(self, domain):
        return {
            'type': 'ir.actions.act_window', 'name': self.env._("Lots Not Released"), 'res_model': 'stock.lot',
            'view_mode': 'list,form',
            'domain': [*domain, ('fp_status', '!=', 'released'), ('quant_ids', 'any', [
                ('location_id.usage', '=', 'internal'), ('quantity', '>', 0)])],
        }
