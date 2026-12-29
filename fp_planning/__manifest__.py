# Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details.
{
    'name': 'Food Processing Workforce Planning',
    'version': '19.0.1.0.0',
    'category': 'Manufacturing/Food Processing',
    'summary': 'Plant roles, workforce menus, shift rosters, crew-to-line assignments, and skills matrix',
    'description': """
Workforce Planning module of the Food Processing ERP Suite (fp_suite).

Reuses fp_base's Work Shifts (fp.work.shift) and production areas/lines, and
fp_safety's employee workplace fields (until moved to fp_base). Plugs into
Food Processing's Workforce and Costing and Configuration menus.

Phase 1:
- Plant Role master (fp.plant.role) with default roles
- Employee Master extension inside the existing Food Safety tab on hr.employee
- Workforce menus under Operations > Workforce and Costing and Configuration > Workforce

Phase 2:
- Weekly Shift Roster (fp.shift.roster) using fp_base's fp.work.shift (net_hours)
- Copy Previous Week wizard
- Calendar, List, Form, Pivot views + My Shifts
""",
    'author': 'Food Processing ERP Suite',
    'license': 'LGPL-3',
    'depends': ['fp_base', 'hr', 'hr_skills', 'hr_holidays', 'fp_production'],
    'data': [
        'security/fp_planning_security.xml',
        'security/ir.model.access.csv',
        'security/fp_planning_rules.xml',
        'data/fp_plant_role_data.xml',
        'wizard/fp_add_shift_wizard_views.xml',
        'wizard/fp_copy_roster_wizard_views.xml',
        'wizard/fp_schedule_confirm_wizard_views.xml',
        'views/fp_plant_role_views.xml',
        'views/hr_employee_views.xml',
        'views/fp_shift_roster_views.xml',
        'views/fp_line_assignment_views.xml',
        'views/fp_labour_time_views.xml',
        'views/fp_shift_handover_views.xml',
        'views/fp_production_schedule_views.xml',
        'views/fp_cert_matrix_views.xml',
        'views/fp_training_views.xml',
        'views/res_config_settings_views.xml',
        'views/fp_workforce_dashboard_views.xml',
        'views/fp_planning_menus.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'fp_planning/static/src/js/shift_roster_calendar.js',
            'fp_planning/static/src/xml/shift_roster_calendar.xml',
            'fp_planning/static/src/js/live_timer.js',
            'fp_planning/static/src/xml/live_timer.xml',
            'fp_planning/static/src/dashboard/*',
        ],
        'web.assets_tests': [
            'fp_planning/static/tests/tours/*.js',
        ],
    },
    'installable': True,
    'application': False,
    'auto_install': False,
    'post_init_hook': '_post_init_hook',
    'uninstall_hook': '_uninstall_hook',
}

