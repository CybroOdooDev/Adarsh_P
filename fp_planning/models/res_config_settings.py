# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    group_fp_planning_handover = fields.Boolean(
        string='Shift Handover',
        implied_group='fp_planning.group_fp_planning_handover',
        help="Show the Shift Handover menu for outgoing and incoming shift supervisor logs.",
    )
    group_fp_planning_certifications = fields.Boolean(
        string='Skills & Certifications',
        implied_group='fp_planning.group_fp_planning_certifications',
        help="Show the Skills and Certification Matrix menu for tracking employee certifications and expiry status.",
    )
    group_fp_planning_training = fields.Boolean(
        string='Training',
        implied_group='fp_planning.group_fp_planning_training',
        help="Show the Training Plans and Training Sessions menus.",
    )

