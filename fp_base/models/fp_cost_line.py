# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models


class FpCostLine(models.Model):
    """Registry of cost entries per batch. Production, workforce and packaging
    write; fp_costing reads."""

    _name = 'fp.cost.line'
    _description = 'Batch Cost Line'
    _order = 'date desc, id desc'
    _check_company_auto = True

    name = fields.Char(required=True)
    res_model = fields.Char(string='Batch model', required=True, index=True)
    res_id = fields.Many2oneReference(string='Batch', model_field='res_model', required=True, index=True)
    cost_type = fields.Selection(
        [('material', 'Material'), ('labour', 'Labour'), ('overhead', 'Overhead'), ('packaging', 'Packaging')],
        required=True, index=True,
    )
    amount = fields.Monetary(required=True)
    quantity = fields.Float(help="Quantity the amount refers to, in the product unit.")
    product_id = fields.Many2one('product.product', check_company=True)
    source_module = fields.Char(required=True)
    date = fields.Date(required=True, default=fields.Date.context_today)
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)
    currency_id = fields.Many2one(related='company_id.currency_id', store=True)

    @api.model
    def register(self, batch, cost_type, amount, name, source_module, product=None, quantity=0.0, date=None):
        """Contract entry point: add one cost entry to a batch."""
        return self.create({
            'name': name,
            'res_model': batch._name,
            'res_id': batch.id,
            'cost_type': cost_type,
            'amount': amount,
            'quantity': quantity,
            'product_id': product.id if product else False,
            'source_module': source_module,
            'date': date or fields.Date.context_today(self),
        })

    @api.model
    def totals_for(self, batch):
        """Return {cost_type: amount} for a batch."""
        groups = self._read_group(
            [('res_model', '=', batch._name), ('res_id', '=', batch.id)], ['cost_type'], ['amount:sum'],
        )
        return {cost_type: amount for cost_type, amount in groups}
