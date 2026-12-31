#############################################################################
#
#    Cybrosys Technologies Pvt. Ltd.
#
#    Copyright (C) 2026-TODAY Cybrosys Technologies(<https://www.cybrosys.com>)
#    Author: Cybrosys Techno Solutions (odoo@cybrosys.com)
#
#    You can modify it under the terms of the GNU LESSER
#    GENERAL PUBLIC LICENSE (LGPL v3), Version 3.
#
#    This program is distributed in the hope that it will be useful,
#    but WITHOUT ANY WARRANTY; without even the implied warranty of
#    MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#    GNU LESSER GENERAL PUBLIC LICENSE (LGPL v3) for more details.
#
#    You should have received a copy of the GNU LESSER GENERAL PUBLIC LICENSE
#    (LGPL v3) along with this program.
#    If not, see <https://www.gnu.org/licenses/>.
#
#############################################################################
{
    "name": "Advanced Backend Theme",
    "summary": "Colours, fonts, layouts, dark mode, branding and a home dashboard for the Odoo backend",
    "version": "20.0.3.5.0",
    "category": "Themes/Backend",
    "author": "Cybrosys Techno Solutions",
    "company": "Cybrosys Technologies Pvt. Ltd.",
    "maintainer": "Cybrosys Techno Solutions",
    "website": "https://www.cybrosys.com",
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
            "advanced_backend_theme/static/src/scss/fonts.scss",
            "advanced_backend_theme/static/src/scss/theme.scss",
            # The frame, then what the styled layouts share, then each layout.
            "advanced_backend_theme/static/src/scss/layouts/frame.scss",
            "advanced_backend_theme/static/src/scss/layouts/floating.scss",
            "advanced_backend_theme/static/src/scss/layouts/workspace.scss",
            "advanced_backend_theme/static/src/scss/layouts/banner.scss",
            "advanced_backend_theme/static/src/scss/layouts/aurora.scss",
            "advanced_backend_theme/static/src/scss/layouts/studio.scss",
            "advanced_backend_theme/static/src/scss/style.scss",
            "advanced_backend_theme/static/src/webclient/**/*",
        ],
        "web.assets_frontend": [
            "advanced_backend_theme/static/src/scss/fonts.scss",
            "advanced_backend_theme/static/src/scss/login.scss",
            "advanced_backend_theme/static/src/portal/portal.scss",
        ],
        # Point of Sale (only used when it is installed).
        "point_of_sale._assets_pos": [
            "advanced_backend_theme/static/src/pos/pos_colors.js",
            "advanced_backend_theme/static/src/pos/pos_colors.scss",
        ],
        # Dark backend for Odoo Community (Enterprise has its own, see ir.http).
        "advanced_backend_theme.assets_web_dark": [
            # Odoo's dark bundle: web.assets_web plus every installed module's
            # *.dark.scss (account, sale, mail, point_of_sale…), not only web's.
            ("include", "web.assets_web_dark"),
            ("before", "web/static/src/scss/primary_variables.scss",
             "advanced_backend_theme/static/src/scss/primary_variables.dark.scss"),
        ],
        "web.assets_tests": [
            "advanced_backend_theme/static/tests/tours/**/*",
        ],
    },
}
