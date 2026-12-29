# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import UserError


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    fp_regulatory_profile_id = fields.Many2one(related='company_id.fp_regulatory_profile_id', readonly=False)
    fp_unit_system = fields.Selection(related='company_id.fp_unit_system', readonly=False)
    fp_temperature_unit = fields.Selection(related='company_id.fp_temperature_unit', readonly=False)

    group_fp_equipment = fields.Boolean(
        string='Equipment and calibration', implied_group='fp_base.group_fp_equipment',
        help="Calibration of thermometers, probes and scales.",
    )
    group_fp_compliance = fields.Boolean(
        string='Renewal calendar', implied_group='fp_base.group_fp_compliance',
        help="Licences, certificates and audits with their renewal dates.",
    )
    group_fp_audit = fields.Boolean(
        string='Audits', implied_group='fp_base.group_fp_audit',
        help="Internal, customer and regulatory audits with checklists, findings and a recurring programme.",
    )

    group_fp_quality_control = fields.Boolean(
        string='Quality control', implied_group='fp_base.group_fp_quality_control',
        help="QC templates and sampling plans, laboratory results (QC checks), specifications, "
             "OOS investigations and certificates of analysis.",
    )
    module_fp_planning = fields.Boolean(
        string='Workforce Planning',
        help="Install and enable fp_planning (plant roles, shift planning, My Shifts, "
             "and crew-to-line assignments).",
    )

    def _get_fp_planning_module(self):
        return self.env['ir.module.module'].sudo().search([('name', '=', 'fp_planning')], limit=1)

    @api.onchange('module_fp_planning')
    def _onchange_module_fp_planning(self):
        module = self._get_fp_planning_module()
        if self.module_fp_planning:
            if not module or module.state == 'uninstallable':
                self.module_fp_planning = False
                return {
                    'warning': {
                        'title': self.env._("Module Not Downloaded"),
                        'message': self.env._(
                            "The 'fp_planning' module is not downloaded or not available in your Apps list. "
                            "Please add 'fp_planning' to your addons path and run Update Apps List first."
                        ),
                    }
                }
        elif module and module.state in ('installed', 'to upgrade', 'to install'):
            self.module_fp_planning = True
            return {
                'warning': {
                    'title': self.env._("Uninstall Blocked"),
                    'message': self.env._(
                        "To prevent accidental loss of shift and crew data, "
                        "please uninstall 'fp_planning' from Apps instead."
                    ),
                }
            }

    def set_values(self):
        module = self._get_fp_planning_module()
        if self.module_fp_planning and (not module or module.state == 'uninstallable'):
            raise UserError(self.env._(
                "The 'fp_planning' module is not downloaded or not available in your Apps list. "
                "Please add 'fp_planning' to your addons path and run Update Apps List first."
            ))
        if not self.module_fp_planning and module and module.state in ('installed', 'to upgrade', 'to install'):
            raise UserError(self.env._(
                "To prevent accidental loss of shift and crew data, "
                "please uninstall 'fp_planning' from Apps instead."
            ))
        return super().set_values()

    def action_fp_apply_config_pack(self):
        return self.env['fp.config.pack'].action_open()
