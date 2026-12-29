# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
{
    'name': 'Food Processing Recipe and Formulation',
    'version': '19.0.1.0.0',
    'category': 'Manufacturing/Food Processing',
    'summary': 'Recipe masters, versioning, scaling, substitutes, allergen roll-up, changeover rules, shelf-life studies and BoM sync',
    'description': """
Recipe and Formulation module of the Food Processing ERP Suite (fp_suite).

Manages food recipes, multi-stage formulations, version lifecycle
(Draft, R&D Trial, QA Approved, Active, Obsolete) with separation of duties,
version comparison, scaling by output or limiting ingredient, approved
substitutes with allergen-change warnings, regulatory allergen roll-up,
allergen changeover cleaning rules, shelf-life studies that set the
product expiry, and automatic Bill of Materials
generation and synchronization.
    """,
    'author': 'Food Processing ERP Suite',
    'license': 'LGPL-3',
    'depends': ['fp_base', 'mrp'],
    'data': [
        'security/fp_recipe_security.xml',
        'security/ir.model.access.csv',
        'security/fp_recipe_rules.xml',
        'data/fp_sequence_data.xml',
        'data/fp_alert_data.xml',
        'data/fp_cron_data.xml',
        'data/fp_kpi_data.xml',
        'data/fp_qc_parameter_data.xml',
        'wizard/fp_recipe_reason_wizard_views.xml',
        'wizard/fp_recipe_compare_wizard_views.xml',
        'wizard/fp_recipe_scale_wizard_views.xml',
        'wizard/fp_mo_substitute_wizard_views.xml',
        'wizard/fp_shelf_life_finish_wizard_views.xml',
        'views/fp_recipe_views.xml',
        'views/fp_recipe_version_views.xml',
        'views/fp_recipe_substitute_views.xml',
        'views/fp_recipe_allergen_views.xml',
        'views/fp_allergen_changeover_views.xml',
        'views/fp_shelf_life_study_views.xml',
        'views/fp_qc_parameter_views.xml',
        'views/fp_quality_type_views.xml',
        'views/mrp_bom_views.xml',
        'views/mrp_production_views.xml',
        'views/product_views.xml',
        'views/res_config_settings_views.xml',
        'views/fp_recipe_menus.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'fp_recipe/static/src/fields/*.js',
        ],
    },
    'installable': True,
    'application': False,
    'auto_install': False,
}
