# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
from odoo import fields, models


class ResCompany(models.Model):
    _inherit = 'res.company'

    fp_business_type = fields.Selection(
        [('manufacturing', 'Manufacturing'), ('distribution', 'Distribution')],
        string='Business type', default='manufacturing', required=True,
        help="Proposes the source of a new product claim: Manufacturing (our supporting document) or "
             "Supply (a finished product we buy and sell on).")


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    group_fp_safety_haccp = fields.Boolean(
        string='HACCP plans', implied_group='fp_safety.group_fp_safety_haccp',
        help="Hazard analysis, critical control points and HACCP plans.",
    )
    group_fp_safety_sanitation = fields.Boolean(
        string='Sanitation and line readiness', implied_group='fp_safety.group_fp_safety_sanitation',
        help="Cleaning plans, cleaning records and line readiness.",
    )
    group_fp_safety_prp = fields.Boolean(
        string='Prerequisite registers', implied_group='fp_safety.group_fp_safety_prp',
        help="Pest control, water tests and foreign-body records.",
    )
    group_fp_safety_hygiene = fields.Boolean(
        string='Food-grade maintenance sign-off', implied_group='fp_safety.group_fp_safety_hygiene',
        help="Hygiene sign-off after maintenance on food-contact equipment.",
    )
    group_fp_safety_detector = fields.Boolean(
        string='Line detection equipment verification', implied_group='fp_safety.group_fp_safety_detector',
        help="Challenge tests and verification for metal detectors, X-ray systems, and line detectors.",
    )
    group_fp_safety_heat_treatment = fields.Boolean(
        string='Heat-treatment records', implied_group='fp_safety.group_fp_safety_heat_treatment',
        help="Time-temperature profiles, validation, and approval for pasteurization, cooking, and sterilization.",
    )
    group_fp_safety_visitor = fields.Boolean(
        string='Visitor and contractor management', implied_group='fp_safety.group_fp_safety_visitor',
        help="Visitor registration, hygiene declarations, safety induction, site entry/exit, and incidents.",
    )
    group_fp_safety_claims = fields.Boolean(
        string='Product claims', implied_group='fp_safety.group_fp_safety_claims',
        help="Product claims on the marks of the product, with their evidence and approval.",
    )
    fp_business_type = fields.Selection(related='company_id.fp_business_type', readonly=False)
    group_fp_safety_em = fields.Boolean(
        string='Environmental monitoring', implied_group='fp_safety.group_fp_safety_em',
        help="Sampling points by zone, swab, air and water results against alert and action limits.",
    )
    group_fp_safety_prework = fields.Boolean(
        string='Pre-work checklists and inspections', implied_group='fp_safety.group_fp_safety_prework',
        help="Workers complete a checklist before every shift; inspectors verify it on the floor.",
    )
    group_fp_safety_incident = fields.Boolean(
        string='Food safety incidents', implied_group='fp_safety.group_fp_safety_incident',
        help="Report, contain, investigate and close food safety incidents, with recalls and notifications.",
    )
    fp_prework_grace_minutes = fields.Integer(
        string='Grace period (minutes)', config_parameter='fp_safety.prework_grace_minutes', default=30,
        help="How long after the shift start a worker can still complete the checklist before being "
             "marked Missed.")
    fp_prework_warning_days = fields.Integer(
        string='Warning look-back (days)', config_parameter='fp_safety.prework_warning_days', default=365,
        help="Warnings issued in this period count when suggesting the next warning level.")
