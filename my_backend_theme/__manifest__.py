{
    "name": "My Backend Theme",
    "summary": "Colours, fonts, layouts, dark mode, branding and a home dashboard for the Odoo backend",
    "version": "20.0.3.2.0",
    "category": "Themes/Backend",
    "author": "Your Company",
    "license": "LGPL-3",
    "depends": ["web", "mail"],
    "data": [
        "security/ir.access.csv",
        "views/res_config_settings_views.xml",
        "views/res_users_views.xml",
        "views/webclient_templates.xml",
        "views/login_templates.xml",
        "views/dashboard_views.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "my_backend_theme/static/src/scss/fonts.scss",
            "my_backend_theme/static/src/scss/theme.scss",
            "my_backend_theme/static/src/scss/layout.scss",
            "my_backend_theme/static/src/scss/style.scss",
            "my_backend_theme/static/src/webclient/**/*",
        ],
        "web.assets_frontend": [
            "my_backend_theme/static/src/scss/fonts.scss",
            "my_backend_theme/static/src/scss/login.scss",
        ],
        # Dark backend for Odoo Community (Enterprise has its own, see ir.http).
        "my_backend_theme.assets_web_dark": [
            ("include", "web.assets_web"),
            "web/static/src/**/*.dark.scss",
            ("before", "web/static/src/scss/primary_variables.scss",
             "my_backend_theme/static/src/scss/primary_variables.dark.scss"),
        ],
        "web.assets_tests": [
            "my_backend_theme/static/tests/tours/**/*",
        ],
    },
}
