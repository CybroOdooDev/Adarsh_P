from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    def init(self):
        """The daily production planning was removed: an older database still has its views (planning settings,
        the planning group of the product form, the plan screens), which break the validation of the views loaded
        before Odoo removes them at the end of the update. Drop those stale views first; the settings view is
        created again from res_config_settings_views.xml during this update."""
        super().init()
        self.env.cr.execute("""
            SELECT v.id FROM ir_ui_view v JOIN ir_model_data d ON d.model = 'ir.ui.view' AND d.res_id = v.id
             WHERE d.module = 'fp_procurement'
               AND (v.model IN ('fp.production.plan', 'fp.production.plan.line') OR v.arch_db::text LIKE '%%fp_plan_%%')""")
        stale = [row[0] for row in self.env.cr.fetchall()]
        if stale:
            self.env.cr.execute("DELETE FROM ir_ui_view WHERE id = ANY(%s)", [stale])
            self.env.cr.execute("DELETE FROM ir_model_data WHERE model = 'ir.ui.view' AND res_id = ANY(%s)", [stale])

    group_fp_collection_shift = fields.Boolean(
        string='Shift-based collection', implied_group='fp_procurement.group_fp_collection_shift',
        help='Record farmer collections per shift (morning, evening, ...), enter them on shift sheets and '
             'price products per shift.',
    )
    fp_weight_tolerance = fields.Float(
        string='Weight tolerance (%)', config_parameter='fp_procurement.livestock_weight_tolerance', default=2.0,
        help='Allowed weight above the ordered weight, and between the animals of an intake and '
             'their vehicle. Beyond it, purchasing confirms the weight before the goods are received.')
    fp_shrinkage_approval_value = fields.Float(
        string='Shrinkage approval above', config_parameter='fp_procurement.shrinkage_approval_value',
        help='Shrinkage worth more than this needs a Food Processing Manager to approve it. 0 = no approval.',
    )
