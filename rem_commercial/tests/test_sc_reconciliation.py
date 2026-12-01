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

from datetime import date
from odoo.tests.common import TransactionCase


class TestScReconciliation(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.tenant = cls.env["res.partner"].create({
            "name": "Global Corp",
        })
        cls.community = cls.env["rem.community"].create({
            "name": "Test Community",
            "code": "COMM03",
            "company_id": cls.company.id,
        })
        cls.building = cls.env["rem.building"].create({
            "name": "Trade Center",
            "code": "BLDG03",
            "community_id": cls.community.id,
            "company_id": cls.company.id,
        })
        cls.unit = cls.env["rem.unit"].create({
            "name": "Floor 5",
            "building_id": cls.building.id,
            "usable_area": 500.0,
            "company_id": cls.company.id,
        })
        cls.lease = cls.env["rem.lease"].create({
            "tenant_id": cls.tenant.id,
            "unit_line_ids": [(0, 0, {
                "unit_id": cls.unit.id,
                "annual_rent": 200000.0,
            })],
            "date_start": date(2026, 1, 1),
            "date_end": date(2026, 12, 31),
            "state": "active",
            "company_id": cls.company.id,
        })
        cls.key = cls.env["rem.sc.key"].create({
            "name": "TC Key",
            "basis": "area",
            "building_id": cls.building.id,
        })
        cls.cat = cls.env["rem.sc.category"].create({
            "name": "Security",
            "recoverable": True,
        })
        cls.budget = cls.env["rem.sc.budget"].create({
            "name": "2026 Operating Budget",
            "building_id": cls.building.id,
            "year": 2026,
            "key_id": cls.key.id,
            "line_ids": [
                (0, 0, {"category_id": cls.cat.id, "amount": 50000.0}),
            ],
        })
        cls.budget.action_approve()

    def test_reconciliation_compute(self):
        recon = self.env["rem.sc.reconciliation"].create({
            "name": "REC-2026-TC",
            "budget_id": self.budget.id,
            "date": date(2026, 12, 31),
        })
        recon.action_compute()
        self.assertEqual(recon.state, "computed")
        self.assertTrue(len(recon.line_ids) > 0)
        line = recon.line_ids[0]
        self.assertEqual(line.days_occupied, 365)
        self.assertTrue(line.actual_share > 0)
