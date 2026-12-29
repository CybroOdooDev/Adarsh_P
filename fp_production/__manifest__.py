# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
{
    'name': 'Food Processing Production',
    'version': '19.0.1.0.0',
    'category': 'Manufacturing/Food Processing',
    'summary': 'Process stages, parameter capture and finished-goods QC on manufacturing orders',
    'description': """
Production module of the Food Processing ERP Suite (fp_suite), built on Odoo Manufacturing.

Flow: Draft -> Confirmed -> In Progress -> Quality Check -> Done (or Cancelled).

* Process order core: pick the product and its recipe; the manufacturing order (MO) takes the
  active recipe version and its BoM, and carries the batch number, plant, line and shift.
* Confirm: checks the recipe version is reviewed and the product is tracked by lots; creates
  the batch lot and copies the process stages of the recipe version with their parameter limits
  and in-process checks.
* Stage sequence: stages run strictly in order (start -> finish -> next unlocks). Starting a
  stage passes the stage gates of fp_base: line sanitation readiness (fp_safety) and the allergen
  changeover rules (fp_recipe). A Food Processing Manager may start a blocked stage with a reason.
* Parameter capture: the operator enters values, compared to the recipe limits, saved and
  locked. A value outside the limits holds the batch (fp_base hold -> NCR -> CAPA).
* In-process checks: a recipe stage may name an in-process QC template, created when the stage
  starts or before it completes; the stage cannot finish while the check is to do. A failed
  check holds the batch.
* Finished product checks: producing the MO puts the output batch in quarantine and creates the
  finished-goods check; pass releases the batch, fail holds it.
* Yield and loss: each stage records its input and actual output; the expected output comes from
  the recipe stage yield. Output short by more than the yield tolerance (Settings) needs a loss
  reason before the stage completes.
* Waste: quantity, category and disposal of the waste of a stage, with its cost (ingredients
  lost + disposal). No stock moves.
* Downtime and OEE: Stop (with a blocking reason) and Restart a running stage. The time is logged
  on Odoo's work-center time log, so Manufacturing's OEE report sees it. Each completed stage and
  order shows Availability x Performance x Quality = OEE.
""",
    'author': 'Food Processing ERP Suite',
    'license': 'LGPL-3',
    'depends': ['fp_base', 'fp_recipe', 'mrp'],
    'data': [
        'security/fp_production_security.xml',
        'security/ir.model.access.csv',
        'security/fp_production_rules.xml',
        'data/fp_production_data.xml',
        'data/fp_production_oee_data.xml',
        'data/fp_waste_data.xml',
        'wizard/fp_process_stage_override_views.xml',
        'wizard/fp_stage_stop_views.xml',
        'wizard/fp_weigh_approval_wizard_views.xml',
        'views/fp_production_oee_views.xml',
        'views/fp_quality_check_views.xml',
        'views/fp_process_reading_views.xml',
        'views/fp_process_stage_views.xml',
        'views/fp_weigh_line_views.xml',
        'views/fp_disassembly_views.xml',
        'views/fp_packing_order_views.xml',
        'views/fp_rework_order_views.xml',
        'views/mrp_production_views.xml',
        'views/res_config_settings_views.xml',
        'views/fp_production_menus.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'fp_production/static/src/dashboard/*',
        ],
        'web.assets_tests': [
            'fp_production/static/tests/tours/*.js',
        ],
    },
    'installable': True,
    'application': False,
    'auto_install': False,
}
