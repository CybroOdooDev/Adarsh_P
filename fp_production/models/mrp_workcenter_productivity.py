# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import fields, models


class MrpWorkcenterProductivity(models.Model):
    """Odoo's work-center time log, also written by the process stages: productive time while a stage runs,
    a stop with its blocking reason while it is stopped. Manufacturing's OEE report and work-center dashboard
    read these logs."""

    _inherit = 'mrp.workcenter.productivity'

    fp_stage_id = fields.Many2one('fp.process.stage', string='Process stage', index='btree_not_null',
                                  ondelete='set null', readonly=True)
    fp_production_id = fields.Many2one(related='fp_stage_id.order_id', store=True, string='Food production order')
    fp_minutes = fields.Float(string='Minutes', compute='_compute_fp_minutes',
                              help="Real minutes between start and end (or now while it is open).")

    def _compute_fp_minutes(self):
        now = fields.Datetime.now()
        for log in self:
            end = log.date_end or now
            log.fp_minutes = max((end - log.date_start).total_seconds() / 60.0, 0.0) if log.date_start else 0.0
