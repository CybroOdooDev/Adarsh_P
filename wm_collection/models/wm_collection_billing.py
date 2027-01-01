from odoo import fields, models


class WmCollectionOrderBilling(models.Model):
    _inherit = 'wm.collection.order'

    collection_billing_type = fields.Selection([
        ('customer_bill', 'Customer Billed (Standard)'),
        ('free', 'Free Collection'),
        ('paid_supplier', 'Paid Collection (Supplier Bill)'),
    ], string='Collection Billing Type', default='customer_bill', required=True, tracking=True)
    vendor_bill_id = fields.Many2one(
        'account.move',
        string='Supplier Bill',
        readonly=True,
        copy=False,
    )

    def _action_complete_one(self):
        res = super()._action_complete_one()
        if self.collection_billing_type == 'paid_supplier' and not self.vendor_bill_id:
            self._create_supplier_bill()
        return res

    def _create_supplier_bill(self):
        self.ensure_one()
        invoice_lines = []
        for line in self.order_line_ids:
            qty = line.weight or line.estimated_weight or 0.0
            if qty <= 0:
                continue
            price = line.price or line.product_id.standard_price or 0.0
            invoice_lines.append((0, 0, {
                'product_id': line.product_id.id,
                'name': line.product_id.display_name,
                'quantity': qty,
                'price_unit': price,
            }))
        if not invoice_lines:
            return
        bill = self.env['account.move'].create({
            'move_type': 'in_invoice',
            'partner_id': self.partner_id.id,
            'invoice_date': fields.Date.today(),
            'invoice_origin': self.name,
            'invoice_line_ids': invoice_lines,
        })
        self.vendor_bill_id = bill.id
        self.message_post(
            body=self.env._("Generated Supplier Bill: %s", bill.name or bill.id)
        )

    def action_view_vendor_bill(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._('Supplier Bill'),
            'res_model': 'account.move',
            'res_id': self.vendor_bill_id.id,
            'view_mode': 'form',
            'target': 'current',
        }
