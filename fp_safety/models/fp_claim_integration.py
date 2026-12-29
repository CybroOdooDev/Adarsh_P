# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models


class ProductTemplate(models.Model):
    _inherit = 'product.template'

    fp_claim_ids = fields.One2many('fp.product.claim', 'product_tmpl_id', string='Claims')
    fp_claim_count = fields.Integer(string='Claim count', compute='_compute_fp_claims')
    fp_label_claim_ids = fields.Many2many('fp.product.claim', string='Declarable claims',
                                          compute='_compute_fp_claims',
                                          help="Approved claims whose certificates and documents are still valid.")
    fp_unsupported_mark_ids = fields.Many2many(
        'fp.dietary.mark', string='Marks without an approved claim', compute='_compute_fp_claims',
        help="Marks on the product that need a claim and have no approved, supported claim. "
             "The label check blocks them.")

    def _compute_fp_claims(self):
        claim_model = self.env['fp.product.claim']
        governed = self._fp_claim_governed_marks()
        for product in self:
            if not product.id:
                product.fp_claim_count = 0
                product.fp_label_claim_ids = False
                product.fp_unsupported_mark_ids = False
                continue
            product.fp_claim_count = claim_model.search_count(
                [('product_tmpl_id', '=', product.id), ('state', '!=', 'withdrawn')])
            label_claims = claim_model._fp_label_claims(product)
            product.fp_label_claim_ids = label_claims
            product.fp_unsupported_mark_ids = (product.fp_dietary_mark_ids & governed) - label_claims.mark_id

    @api.model
    def _fp_claim_governed_marks(self):
        """Marks that may be declared only with an approved claim: every dietary and certification mark."""
        return self.env['fp.dietary.mark'].sudo().search([])

    def _fp_declarable_claims(self):
        """For the label builder (Batch Record and Labeling): the claims that may be declared."""
        self.ensure_one()
        return self.env['fp.product.claim']._fp_label_claims(self)

    def action_fp_view_claims(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window', 'name': self.env._("Claims"),
            'res_model': 'fp.product.claim', 'view_mode': 'list,form',
            'domain': [('product_tmpl_id', '=', self.id)],
            'context': {'default_product_tmpl_id': self.id},
        }


class FpGateCheck(models.AbstractModel):
    """Label check: only approved and supported claims may be declared.

    The record is the product (template or variant) or any record with a ``product_id`` (lot, production
    order, label). Every mark on the product's Food tab needs an approved, supported claim."""

    _inherit = 'fp.gate.check'

    @api.model
    def _fp_gate_rules(self, event, record):
        failures = super()._fp_gate_rules(event, record)
        if event != 'label_check' or not record:
            return failures
        product = self._fp_claim_product(record)
        if not product:
            return failures
        label_claims = self.env['fp.product.claim']._fp_label_claims(product)
        governed = self.env['product.template']._fp_claim_governed_marks()
        for mark in (product.sudo().fp_dietary_mark_ids & governed) - label_claims.mark_id:
            failures.append(('claim_not_approved', self.env._(
                "The %(mark)s mark may not be declared on %(product)s: there is no approved claim with "
                "valid evidence.", mark=mark.name, product=product.display_name)))
        return failures

    @api.model
    def _fp_claim_product(self, record):
        record = record[:1]
        if record._name == 'product.template':
            return record
        if record._name == 'product.product':
            return record.product_tmpl_id
        if 'product_id' in record._fields and record.product_id._name == 'product.product':
            return record.product_id.product_tmpl_id
        if 'product_tmpl_id' in record._fields and record.product_tmpl_id._name == 'product.template':
            return record.product_tmpl_id
        return False
