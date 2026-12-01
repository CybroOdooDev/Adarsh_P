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

from datetime import date, timedelta
from odoo.tests.common import TransactionCase


class TestTurnoverRent(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.tenant = cls.env["res.partner"].create({
            "name": "Luxury Retailer LLC",
        })
        cls.community = cls.env["rem.community"].create({
            "name": "Test Community",
            "code": "COMM02",
            "company_id": cls.company.id,
        })
        cls.building = cls.env["rem.building"].create({
            "name": "Mall of Real Estate",
            "code": "BLDG02",
            "community_id": cls.community.id,
            "company_id": cls.company.id,
        })
        cls.unit = cls.env["rem.unit"].create({
            "name": "Shop G-01",
            "building_id": cls.building.id,
            "company_id": cls.company.id,
        })
        cls.lease = cls.env["rem.lease"].create({
            "tenant_id": cls.tenant.id,
            "unit_line_ids": [(0, 0, {
                "unit_id": cls.unit.id,
                "annual_rent": 120000.0,
            })],
            "date_start": date.today() - timedelta(days=180),
            "date_end": date.today() + timedelta(days=180),
            "state": "active",
            "company_id": cls.company.id,
        })

    def test_natural_breakpoint(self):
        # 120,000 annual rent @ 10% turnover rate -> natural breakpoint = 1,200,000
        clause = self.env["rem.turnover.clause"].create({
            "lease_id": self.lease.id,
            "percent": 10.0,
            "breakpoint_type": "natural",
            "report_frequency": "monthly",
        })
        self.assertAlmostEqual(clause.breakpoint_amount, 1200000.0)

    def test_turnover_rent_calculation(self):
        # Monthly breakpoint = 1,200,000 / 12 = 100,000
        clause = self.env["rem.turnover.clause"].create({
            "lease_id": self.lease.id,
            "percent": 10.0,
            "breakpoint_type": "natural",
            "report_frequency": "monthly",
        })
        # Tenant reports 150,000 net sales in the month -> eligible sales = 50,000
        # Turnover rent = 50,000 * 10% = 5,000
        report = self.env["rem.sales.report"].create({
            "lease_id": self.lease.id,
            "period_start": date.today() - timedelta(days=30),
            "period_end": date.today(),
            "gross_sales": 160000.0,
            "deductions": 10000.0,
        })
        self.assertEqual(report.net_sales, 150000.0)
        self.assertAlmostEqual(report.turnover_rent, 5000.0)
