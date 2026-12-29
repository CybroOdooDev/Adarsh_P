# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import fields, models

from .fp_process_stage import QC_TRIGGERS


class MrpRoutingWorkcenter(models.Model):
    """A process stage (operation of a recipe version's bill of materials) may name an in-process QC check,
    created on the manufacturing order's stage when it starts or before it completes."""

    _inherit = 'mrp.routing.workcenter'

    fp_qc_template_id = fields.Many2one(
        'fp.quality.test.template', string='In-process check', domain="[('check_type', '=', 'in_process')]",
        help="QC template (type In-process) checked during this stage. The stage cannot finish until the check "
             "is validated.")
    fp_qc_trigger = fields.Selection(QC_TRIGGERS, string='Check when', default='end')
