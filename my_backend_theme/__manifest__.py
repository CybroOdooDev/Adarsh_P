{
    "name": "My Backend Theme",
    "summary": "Colours, fonts, layouts, dark mode, branding and a home dashboard for the Odoo backend",
    "version": "20.0.3.5.0",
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
            # The frame, then what the styled layouts share, then each layout.
            "my_backend_theme/static/src/scss/layouts/frame.scss",
            "my_backend_theme/static/src/scss/layouts/floating.scss",
            "my_backend_theme/static/src/scss/layouts/workspace.scss",
            "my_backend_theme/static/src/scss/layouts/banner.scss",
            "my_backend_theme/static/src/scss/layouts/aurora.scss",
            "my_backend_theme/static/src/scss/layouts/studio.scss",
            "my_backend_theme/static/src/scss/style.scss",
            "my_backend_theme/static/src/webclient/**/*",
        ],
        "web.assets_frontend": [
            "my_backend_theme/static/src/scss/fonts.scss",
            "my_backend_theme/static/src/scss/login.scss",
            "my_backend_theme/static/src/portal/portal.scss",
        ],
        # Point of Sale (only used when it is installed).
        "point_of_sale._assets_pos": [
            "my_backend_theme/static/src/pos/pos_colors.js",
            "my_backend_theme/static/src/pos/pos_colors.scss",
        ],
        # Dark backend for Odoo Community (Enterprise has its own, see ir.http).
        "my_backend_theme.assets_web_dark": [
            # Odoo's dark bundle: web.assets_web plus every installed module's
            # *.dark.scss (account, sale, mail, point_of_sale…), not only web's.
            ("include", "web.assets_web_dark"),
            ("before", "web/static/src/scss/primary_variables.scss",
             "my_backend_theme/static/src/scss/primary_variables.dark.scss"),
        ],
        "web.assets_tests": [
            "my_backend_theme/static/tests/tours/**/*",
        ],
    },
}
