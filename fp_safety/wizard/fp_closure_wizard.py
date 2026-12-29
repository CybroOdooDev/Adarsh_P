# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import models


class FpClosureWizard(models.TransientModel):
    _inherit = 'fp.closure.wizard'

    def _fp_may_close(self, ncrs, capas):
        """Food Safety closes environmental samples and water tests, so it also closes what they raised."""
        ncrs_of_capas = ncrs | capas.sudo().ncr_id
        if ncrs_of_capas and self.env.user.has_group('fp_safety.group_fp_food_safety') and all(
                ncr.source_model in ('fp.em.sample', 'fp.water.test') for ncr in ncrs_of_capas.sudo()):
            return True
        return super()._fp_may_close(ncrs, capas)
