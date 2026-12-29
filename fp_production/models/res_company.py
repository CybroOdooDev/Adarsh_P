# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import fields, models


class ResCompany(models.Model):
    _inherit = 'res.company'

    fp_yield_tolerance_pct = fields.Float(
        string='Yield tolerance (%)', default=2.0,
        help="A stage whose actual output is below its expected output by more than this percentage needs a "
             "loss reason before it can be completed.")


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    fp_yield_tolerance_pct = fields.Float(related='company_id.fp_yield_tolerance_pct', readonly=False)
