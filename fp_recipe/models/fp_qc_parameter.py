# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.tools.sql import column_exists

from odoo.addons.fp_base.models.fp_quality_spec import TEST_TYPES


class FpQcParameter(models.Model):
    _inherit = 'fp.qc.parameter'

    is_shelf_life = fields.Boolean(
        string='Shelf-Life Study',
        help="Changes while the product is stored. Only these parameters are offered on shelf-life studies.",
    )
    shelf_life_test_type = fields.Selection(
        TEST_TYPES, string='Shelf-Life Test Type', default='numeric',
        help="Filled in on the study when this parameter is chosen.",
    )

    def _auto_init(self):
        """Tick the parameters of fp_base that matter for shelf life, once: when the field is added."""
        is_new = not column_exists(self.env.cr, self._table, 'is_shelf_life')
        res = super()._auto_init()
        if is_new:
            self.env.cr.execute("""
                UPDATE fp_qc_parameter SET is_shelf_life = TRUE
                 WHERE id IN (SELECT res_id FROM ir_model_data
                               WHERE module = 'fp_base' AND model = 'fp.qc.parameter'
                                 AND name IN ('qc_ph', 'qc_moisture', 'qc_water_activity'))
            """)
        return res

    @api.model
    def _fp_sync_shelf_life_parameters(self):
        """The parameters delivered for shelf-life studies are archived while the feature is switched off.

        Parameters shared with other quality checks (pH) or added by the user are left alone, and so is a
        delivered one that the user archived while using the feature.
        """
        used = (self.env.ref('fp_recipe.group_fp_recipe_shelf_life')
                in self.env.ref('base.group_user').sudo().all_implied_ids)
        ids = self.env['ir.model.data'].sudo().search([
            ('module', '=', 'fp_recipe'), ('model', '=', 'fp.qc.parameter')]).mapped('res_id')
        delivered = self.sudo().with_context(active_test=False).browse(ids).exists()
        active = delivered.filtered('active')
        if used and not active:
            delivered.active = True
        elif not used:
            active.active = False
