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

from odoo.tests.common import TransactionCase


class TestScBudget(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.community = cls.env["rem.community"].create({
            "name": "Test Community",
            "code": "COMM01",
            "company_id": cls.company.id,
        })
        cls.building = cls.env["rem.building"].create({
            "name": "Commercial Tower 1",
            "code": "BLDG01",
            "community_id": cls.community.id,
            "company_id": cls.company.id,
        })
        cls.unit1 = cls.env["rem.unit"].create({
            "name": "Suite 101",
            "building_id": cls.building.id,
            "usable_area": 100.0,
            "company_id": cls.company.id,
        })
        cls.unit2 = cls.env["rem.unit"].create({
            "name": "Suite 102",
            "building_id": cls.building.id,
            "usable_area": 300.0,
            "company_id": cls.company.id,
        })
        cls.key = cls.env["rem.sc.key"].create({
            "name": "Area Key",
            "basis": "area",
            "building_id": cls.building.id,
        })
        cls.cat = cls.env["rem.sc.category"].create({
            "name": "Cleaning & Janitorial",
            "recoverable": True,
        })

    def test_key_shares_area_ratio(self):
        # Total area = 400. Unit 1 = 100 (25%), Unit 2 = 300 (75%)
        shares = self.key._get_shares()
        self.assertAlmostEqual(shares[self.unit1.id], 0.25)
        self.assertAlmostEqual(shares[self.unit2.id], 0.75)

    def test_budget_approval(self):
        budget = self.env["rem.sc.budget"].create({
            "name": "2026 Budget",
            "building_id": self.building.id,
            "year": 2026,
            "key_id": self.key.id,
            "billing_frequency": "quarterly",
            "line_ids": [
                (0, 0, {"category_id": self.cat.id, "amount": 100000.0}),
            ],
        })
        self.assertEqual(budget.total, 100000.0)
        budget.action_approve()
        self.assertEqual(budget.state, "approved")
