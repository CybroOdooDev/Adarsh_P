# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
{
    'name': 'Food Processing Safety',
    'version': '19.0.1.0.0',
    'category': 'Manufacturing/Food Processing',
    'summary': 'HACCP, CCP monitoring, equipment, sanitation, compliance, '
               'certifications '
               'and product claims for food plants',
    'description': """
Food safety module of the Food Processing ERP Suite (fp_suite).

Depends on fp_base for holds, gates, NCR, audit trail and the Food Processing
app menus. It adds no app of its own: every screen opens from the Food
Processing app. Each feature area has its own Settings switch.

Included now: hazard and CCP masters (critical limits stored in Celsius and
kilogram, shown in the company unit), the HACCP plan, CCP monitoring readings
with automatic hold and NCR on a deviation, and corrective actions with QA
verification before an NCR can be closed.

Also included: equipment calibration (a CCP reading is blocked with an
out-of-calibration instrument), sanitation plans and cleaning records with
line readiness (a production stage cannot start on a line that is not ready),
and a renewal calendar for licences, certificates and audits.

Prerequisite registers: pest control, water tests (sampling points, microbiological, chemical and
physical parameters against limits) and foreign-body records
(a finding opens an NCR with a corrective action), and a hygiene sign-off
after maintenance on food-contact equipment.

Pre-work checklists and inspections: every worker completes a hygiene checklist before
each shift (cleared / not cleared / missed, with a to-do for the supervisor). Hygiene
inspectors verify the checks on the floor and take action against workers who did not
follow them: notes, escalating warnings, suspension, retraining, or an NCR.

Environmental monitoring: sampling points by hygiene zone, swab, air and water
samples with microbial results judged against alert and action limits, NCR and
CAPA on an excursion, a follow-up re-test, area hold for a pathogen or Zone 1
failure, trends and excursions by zone.

Food safety incidents: report, classify, contain (hold and trace lots to customers),
investigate through the NCR/CAPA, decide a withdrawal or recall, and close with lessons
learned. A new incident pops up a warning with a beep in every user's browser.

Line detection equipment verification: challenge tests and verification for metal detectors,
X-ray systems, and line detectors with calibration/hygiene gates and failure holds.

Heat-treatment records: time-temperature profiles, automatic validation, multi-stage
approval, and lethality-deviation holds/NCR/CAPA for pasteurization, cooking, and sterilization.

Visitor and contractor management: registration, hygiene and PPE declarations, safety
induction, site entry/exit control, contractor work authorization, and incident traceability.
""",
    'author': 'Food Processing ERP Suite',
    'license': 'LGPL-3',
    'depends': ['fp_base', 'maintenance', 'mail', 'hr'],
    'data': [
        'security/fp_safety_security.xml',
        'security/ir.model.access.csv',
        'security/fp_safety_rules.xml',
        'data/fp_safety_sequence_data.xml',
        'data/fp_hazard_data.xml',
        'data/fp_safety_alert_data.xml',
        'data/fp_claim_data.xml',
        'wizard/fp_claim_reason_wizard_views.xml',
        'data/fp_prework_data.xml',
        'data/fp_incident_data.xml',
        'data/fp_em_data.xml',
        'data/fp_rm_treatment_parameter_data.xml',
        'data/fp_water_parameter_data.xml',
        'views/fp_hazard_views.xml',
        'views/fp_ccp_views.xml',
        'views/fp_haccp_plan_views.xml',
        'views/fp_ccp_log_views.xml',
        'views/fp_sanitation_views.xml',
        'views/fp_prp_views.xml',
        'views/fp_detector_views.xml',
        'views/fp_heat_treatment_views.xml',
        'views/fp_visit_views.xml',
        'views/fp_product_claim_views.xml',
        'views/fp_rm_treatment_views.xml',
        'views/fp_prework_views.xml',
        'views/fp_prework_inspection_views.xml',
        'report/fp_prework_reports.xml',
        'views/fp_incident_views.xml',
        'report/fp_incident_reports.xml',
        'views/fp_em_organism_views.xml',
        'views/fp_em_limit_views.xml',
        'views/fp_em_site_views.xml',
        'views/fp_em_sample_views.xml',
        'report/fp_em_reports.xml',
        'views/fp_capa_views.xml',
        'views/fp_ncr_em_views.xml',
        'views/res_config_settings_views.xml',
        'views/fp_safety_menus.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'fp_safety/static/src/js/incident_alert_service.js',
            'fp_safety/static/src/js/detector_actual_result_field.js',
        ],
    },
    'installable': True,
    'application': False,
    'auto_install': False,
    'post_init_hook': '_post_init_hook',
}
