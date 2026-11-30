# -*- coding: utf-8 -*-
#############################################################################
#
#    Cybrosys Technologies Pvt. Ltd.
#
#    Copyright (C) 2026-TODAY Cybrosys Technologies(<https://www.cybrosys.com>)
#    Author: Cybrosys Techno Solutions(<https://www.cybrosys.com>)
#
#    You can modify it under the terms of the GNU LESSER
#    GENERAL PUBLIC LICENSE (LGPL v3), Version 3.
#
#    This program is distributed in the hope that it will be useful,
#    but WITHOUT ANY WARRANTY; without even the implied warranty of
#    MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#    GNU LESSER GENERAL PUBLIC LICENSE (LGPL v3) for more details.
#
#############################################################################

{
    "name": "Real Estate - Document & Compliance Vault",
    "version": "20.0.1.0.0",
    "category": "Real Estate",
    "summary": "Typed documents, expiry tracking, and workflow compliance checks",
    "author": "Cybrosys Techno Solutions",
    "company": "Cybrosys Techno Solutions",
    "maintainer": "Cybrosys Techno Solutions",
    "website": "https://www.cybrosys.com",
    "license": "LGPL-3",
    "images": ["static/description/banner.jpg"],
    "depends": [
        "rem_base",
    ],
    "data": [
        "security/ir.access.csv",
        "data/rem_document_type_data.xml",
        "data/mail_activity_type_data.xml",
        "data/ir_cron_data.xml",
        "views/rem_document_views.xml",
        "views/rem_document_type_views.xml",
        "views/rem_document_requirement_views.xml",
        "views/rem_unit_views.xml",
        "views/menus.xml",
    ],
    "demo": [
        "demo/rem_document_demo.xml",
    ],
    "assets": {},
    "installable": True,
    "application": False,
}
