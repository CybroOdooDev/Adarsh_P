# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models


class ProductTemplate(models.Model):
    _name = 'product.template'
    _inherit = ['product.template', 'fp.audit.mixin']
    _fp_audit_fields = (
        'fp_is_food', 'fp_is_ingredient', 'fp_storage_class_id', 'fp_default_lot_status',
        'fp_allergen_ids', 'fp_may_contain_allergen_ids', 'fp_dietary_mark_ids',
    )

    fp_is_food = fields.Boolean(string='Food product', tracking=True)
    fp_is_ingredient = fields.Boolean(string='Ingredient')
    fp_specification = fields.Html(string='Specification')
    fp_storage_class_id = fields.Many2one('fp.storage.class', string='Storage class')
    fp_default_lot_status = fields.Selection(
        [('quarantine', 'Quarantine'), ('released', 'Released')], string='New lot status',
        default='quarantine', required=True,
        help="Status a new lot of this food product starts with. Quarantine blocks use until QA releases it.",
    )
    fp_allergen_ids = fields.Many2many(
        'fp.allergen', 'fp_product_allergen_rel', 'product_tmpl_id', 'allergen_id', string='Contains',
    )
    fp_may_contain_allergen_ids = fields.Many2many(
        'fp.allergen', 'fp_product_may_contain_rel', 'product_tmpl_id', 'allergen_id', string='May contain',
    )
    fp_dietary_mark_ids = fields.Many2many(
        'fp.dietary.mark', 'fp_product_mark_rel', 'product_tmpl_id', 'mark_id', string='Dietary and certification marks',
    )
    fp_nutrient_ids = fields.One2many('fp.product.nutrient', 'product_tmpl_id', string='Nutrients per 100 g')

    @api.onchange('categ_id')
    def _onchange_categ_id_fp(self):
        categ = self.categ_id
        if categ.fp_is_food:
            self.fp_is_food = True
            if categ.fp_storage_class_id:
                self.fp_storage_class_id = categ.fp_storage_class_id
            if categ.fp_default_lot_status:
                self.fp_default_lot_status = categ.fp_default_lot_status

    def _fp_qc_required(self):
        """Food products whose new lots start in Quarantine need QC."""
        self.ensure_one()
        return bool(self.fp_is_food and self.fp_default_lot_status == 'quarantine')
