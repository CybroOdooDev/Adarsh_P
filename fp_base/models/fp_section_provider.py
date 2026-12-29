# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import api, models


class FpSectionProvider(models.AbstractModel):
    """Registry of batch record sections. Each module inherits this model and
    appends its own sections; fp_batchrecord calls ``get_sections``.

    A section is a dict: ``sequence``, ``module``, ``title`` and ``lines``
    (a list of dicts with ``label`` and ``value``).
    """

    _name = 'fp.section.provider'
    _description = 'Batch Record Section Provider'

    @api.model
    def _fp_sections(self, batch):
        return []

    @api.model
    def get_sections(self, batch):
        return sorted(self._fp_sections(batch), key=lambda section: section.get('sequence', 100))
