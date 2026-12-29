# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models


class FpQualityCheck(models.Model):
    """The finished-goods check of a staged manufacturing order: the order can be produced once it passes. A failed
    check holds the batch through fp_base (hold, NCR, OOS)."""

    _inherit = 'fp.quality.check'

    fp_production_id = fields.Many2one(
        'mrp.production', string='Manufacturing order', index='btree_not_null', ondelete='set null', readonly=True,
        copy=False)
    fp_stage_id = fields.Many2one(
        'fp.process.stage', string='Process stage', index='btree_not_null', ondelete='set null', readonly=True,
        copy=False, help="Stage whose in-process check this is: the stage cannot finish while it is to do.")

    @api.model_create_multi
    def create(self, vals_list):
        # a retest stays on the order of the check it repeats
        for vals in vals_list:
            if vals.get('retest_of_id') and not vals.get('fp_production_id'):
                original = self.browse(vals['retest_of_id'])
                vals['fp_production_id'] = original.fp_production_id.id
                vals.setdefault('fp_stage_id', original.fp_stage_id.id)
        return super().create(vals_list)

    def _on_pass(self):
        result = super()._on_pass()
        if self.fp_production_id:
            self.fp_production_id.sudo()._fp_on_check_passed(self)
        return result
