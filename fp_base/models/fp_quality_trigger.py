# -*- coding: utf-8 -*-
from odoo import fields, models

from .fp_quality_test_template import CHECK_TYPES


class FpQualityTrigger(models.Model):
    _name = 'fp.quality.trigger'
    _description = 'Quality Trigger Point'
    _order = 'sequence, id'

    name = fields.Char(required=True)
    active = fields.Boolean(default=True)
    sequence = fields.Integer(default=10)
    picking_type_id = fields.Many2one(
        'stock.picking.type', string='Operation Type', required=True,
        help="A check is created for each matching move when a transfer of this type is confirmed.")
    check_type = fields.Selection(CHECK_TYPES, required=True, default='receipt')
    template_id = fields.Many2one(
        'fp.quality.test.template', string='QC Template',
        help="Leave empty to pick the template (or approved specification) of each product. A chosen template "
             "that has a product checks that product only.")
    template_product_id = fields.Many2one(
        related='template_id.product_id', string='Template Product')
    product_ids = fields.Many2many(
        'product.product', string='Products',
        domain="[('id', '=', template_product_id)] if template_product_id else []",
        help="Limit the trigger to these products. When a test template with products is chosen, "
             "only the products of that template are offered.")
    only_qc_products = fields.Boolean(
        'Only Quarantine Products', default=True,
        help="Receipt triggers only: skip products that need no QC (only food products "
             "starting in Quarantine are checked).")
    company_id = fields.Many2one('res.company', default=lambda s: s.env.company)

    def _has_tests(self, product):
        """Tell whether a check made by this trigger for the product would have test lines."""
        self.ensure_one()
        template = self.template_id or self.env['fp.quality.test.template'].sudo()._find_for(
            product, self.check_type)
        return bool(template.line_ids or self.env['fp.quality.spec'].sudo()._find_approved(
            product, self.check_type).line_ids)

    def _matches(self, move):
        """Tell whether this trigger applies to the stock move (QC product and product filter)."""
        self.ensure_one()
        product = move.product_id
        # the quarantine filter belongs to receipts; in-process and finished checks
        # are selected by the trigger's products and by having a template or specification
        if (self.only_qc_products and self.check_type == 'receipt'
                and not product.product_tmpl_id._fp_qc_required()):
            return False
        if self.product_ids and product not in self.product_ids:
            return False
        # the chosen template may be made for one product: other products are not checked with it
        if self.template_id.product_id and product != self.template_id.product_id:
            return False
        return True
