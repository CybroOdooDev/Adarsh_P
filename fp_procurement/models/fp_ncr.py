from odoo import fields, models


class FpNcr(models.Model):
    """Show on an NCR everything filed under it from procurement: an NCR raised for a delivery (gate entry)
    is shared by every failed carcass of that delivery, and each trimmed carcass holds its lot under it."""

    _inherit = 'fp.ncr'

    fp_carcass_ids = fields.One2many(
        'carcass.intake', 'fp_ncr_id', string='Carcasses', readonly=True,
        help='The carcasses whose inspection findings were recorded on this NCR.')
    fp_hold_ids = fields.One2many(
        'fp.hold', 'ncr_id', string='Holds', readonly=True,
        help='Every hold filed under this NCR, open or closed. The Hold field above shows only the first.')
