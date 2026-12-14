# -*- coding: utf-8 -*-
##############################################################################
#
#    Cybrosys Technologies Pvt. Ltd.
#
#    Copyright (C) 2026-TODAY Cybrosys Technologies(<https://www.cybrosys.com>)
#    Author: Cybrosys Technologies (odoo@cybrosys.com)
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
#    If not, see <http://www.gnu.org/licenses/>.
#
##############################################################################

{
    "name": "Real Estate - Commercial Leasing, Turnover Rent & Service Charges",
    "version": "20.0.1.0.0",
    "category": "Real Estate",
    "summary": "Turnover (percentage) rent clauses, tenant certified sales reports, service charge budgets, apportionment keys, and year-end reconciliations",
    "author": "Cybrosys Techno Solutions",
    "company": "Cybrosys Techno Solutions",
    "maintainer": "Cybrosys Techno Solutions",
    "website": "https://www.cybrosys.com",
    "license": "LGPL-3",
    "images": ["static/description/banner.jpg"],
    "depends": [
        "rem_base",
        "rem_lease",
        "account",
        "product",
        "mail",
    ],
    "data": [
        "security/rem_commercial_security.xml",
        "security/ir.access.csv",
        "data/product_data.xml",
        "data/rem_sc_category_data.xml",
        "data/ir_sequence_data.xml",
        "data/ir_cron_data.xml",
        "views/rem_turnover_views.xml",
        "views/rem_sales_report_views.xml",
        "views/rem_sc_budget_views.xml",
        "views/rem_sc_reconciliation_views.xml",
        "views/rem_lease_views.xml",
        "views/menus.xml",
        "report/rem_sc_statement_templates.xml",
    ],
    "installable": True,
    "application": False,
}
