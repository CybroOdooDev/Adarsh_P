# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    group_fp_weigh_dispense = fields.Boolean(
        string='Weigh-up and dispensing tolerance',
        implied_group='fp_production.group_fp_weigh_dispense',
        help="Require operators to scan/pick ingredient lots and weigh within recipe tolerance. "
             "Out-of-tolerance weigh-ups require second-person supervisor approval.",
    )
    fp_weigh_default_tolerance_pct = fields.Float(
        string='Default weigh tolerance (%)',
        config_parameter='fp_production.weigh_default_tolerance_pct',
        default=1.0,
        help="Fallback tolerance used when a recipe line leaves Weigh Tolerance (%) at 0.",
    )
    group_fp_mass_balance = fields.Boolean(
        string='By-products and mass balance',
        implied_group='fp_production.group_fp_mass_balance',
        help="Track batch mass balance (Input = Output + By-Products + Waste + Loss) on manufacturing orders "
             "and flag gaps exceeding the configured limit.",
    )
    fp_mass_balance_limit_pct = fields.Float(
        string='Max mass balance gap (%)',
        config_parameter='fp_production.mass_balance_limit_pct',
        default=2.0,
        help="Maximum allowed unexplained mass balance gap percentage before the order is flagged.",
    )
    group_fp_disassembly = fields.Boolean(
        string='Multi-output disassembly',
        implied_group='fp_production.group_fp_disassembly',
        help="Split one source lot into many weighed output lots (cuts, grades, by-products, and waste) "
             "with expiry capping and mass balance.",
    )
    group_fp_packing = fields.Boolean(
        string='Packing orders',
        implied_group='fp_production.group_fp_packing',
        help="Pack released bulk lots with packaging materials into packed lots linked back to the bulk lot.",
    )
    group_fp_rework = fields.Boolean(
        string='Rework batches',
        implied_group='fp_production.group_fp_rework',
        help="Rework rejected lots into new quarantined lots that keep source lineage and allergens.",
    )
    fp_rework_max_pct = fields.Float(
        string='Max rework limit (%)',
        config_parameter='fp_production.rework_max_pct',
        default=10.0,
        help="Default maximum rework percentage allowed when blending rework into a batch. "
             "Additions above this percentage are blocked.",
    )
