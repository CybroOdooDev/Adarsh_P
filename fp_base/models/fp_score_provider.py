# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import api, models


class FpScoreProvider(models.AbstractModel):
    """Registry of supplier score inputs. Quality and procurement inherit this
    model and append inputs; fp_supplier calls ``get_scores``.

    An input is a dict: ``code``, ``label``, ``value`` (0-100) and ``weight``.
    """

    _name = 'fp.score.provider'
    _description = 'Supplier Score Provider'

    @api.model
    def _fp_scores(self, partner, date_from=None, date_to=None):
        return []

    @api.model
    def get_scores(self, partner, date_from=None, date_to=None):
        return self._fp_scores(partner, date_from, date_to)
