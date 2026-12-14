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

from odoo import fields, models


class RemScKey(models.Model):
    _name = "rem.sc.key"
    _description = "Service Charge Apportionment Key"
    _order = "name asc"

    name = fields.Char(string="Apportionment Key Name", required=True)
    basis = fields.Selection([
        ("area", "Usable / Leasable Area Ratio"),
        ("fixed_share", "Fixed Agreed Percentage"),
        ("meter", "Sub-Metered Usage"),
    ], string="Apportionment Basis", default="area", required=True)
    building_id = fields.Many2one(
        "rem.building",
        string="Building",
        required=True,
    )
    excluded_unit_ids = fields.Many2many(
        "rem.unit",
        "rem_sc_key_unit_exclude_rel",
        "key_id",
        "unit_id",
        string="Excluded Units",
        domain="[('building_id', '=', building_id)]",
        help="Units excluded from this service charge schedule (e.g. landlord-owned common facilities)",
    )
    share_line_ids = fields.One2many(
        "rem.sc.key.line",
        "key_id",
        string="Unit Fixed Shares",
    )
    company_id = fields.Many2one(
        "res.company",
        related="building_id.company_id",
        store=True,
        readonly=True,
    )
    active = fields.Boolean(default=True)

    def _get_shares(self, date=None):
        """Returns dict mapping unit_id -> apportionment weight (float from 0.0 to 1.0)."""
        self.ensure_one()
        shares = {}
        all_units = self.env["rem.unit"].search([
            ("building_id", "=", self.building_id.id),
            ("id", "not in", self.excluded_unit_ids.ids),
        ])
        if not all_units:
            return {}

        if self.basis == "fixed_share":
            total_fixed = sum(self.share_line_ids.mapped("share_percent")) or 100.0
            for line in self.share_line_ids:
                if line.unit_id.id not in self.excluded_unit_ids.ids:
                    shares[line.unit_id.id] = (line.share_percent or 0.0) / total_fixed
        else:
            # Area basis default
            def _get_area(u):
                return (
                    getattr(u, "usable_area", 0.0)
                    or getattr(u, "total_area", 0.0)
                    or getattr(u, "internal_area", 0.0)
                    or getattr(u, "gross_area", 0.0)
                    or 100.0
                )

            total_area = sum(_get_area(u) for u in all_units) or 1.0
            for u in all_units:
                area = _get_area(u)
                shares[u.id] = area / total_area

        return shares


class RemScKeyLine(models.Model):
    _name = "rem.sc.key.line"
    _description = "Service Charge Key Fixed Share Line"

    key_id = fields.Many2one("rem.sc.key", required=True, ondelete="cascade")
    unit_id = fields.Many2one(
        "rem.unit",
        string="Unit",
        required=True,
        domain="[('building_id', '=', parent.building_id)]",
    )
    share_percent = fields.Float(string="Share Percentage (%)", required=True, digits=(6, 3))
