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

from odoo import api, fields, models, _
from odoo.exceptions import ValidationError


class RemTurnoverClause(models.Model):
    _name = "rem.turnover.clause"
    _description = "Retail Lease Turnover Rent Clause"
    _order = "lease_id asc, id desc"

    lease_id = fields.Many2one(
        "rem.lease",
        string="Tenancy Lease",
        required=True,
        ondelete="cascade",
        index=True,
    )
    percent = fields.Float(
        string="Turnover Rate (%)",
        required=True,
        digits=(5, 2),
        help="Percentage of gross or certified net sales payable as turnover rent",
    )
    breakpoint_type = fields.Selection([
        ("natural", "Natural Breakpoint (Annual Base Rent ÷ Rate)"),
        ("fixed", "Fixed Breakpoint (Custom Threshold)"),
    ], string="Breakpoint Type", default="natural", required=True)
    fixed_breakpoint_amount = fields.Monetary(
        string="Agreed Fixed Breakpoint",
        currency_field="currency_id",
        help="Sales threshold above which turnover rent becomes payable",
    )
    breakpoint_amount = fields.Monetary(
        string="Effective Annual Breakpoint",
        currency_field="currency_id",
        compute="_compute_breakpoint_amount",
        store=True,
        help="Annual sales threshold above which turnover rent applies",
    )
    report_frequency = fields.Selection([
        ("monthly", "Monthly"),
        ("quarterly", "Quarterly"),
    ], string="Reporting Frequency", default="monthly", required=True)
    min_rent = fields.Monetary(
        string="Minimum Guaranteed Additional Rent",
        currency_field="currency_id",
        help="Minimum turnover rent floor payable per period regardless of turnover calculation",
    )
    max_rent = fields.Monetary(
        string="Turnover Rent Cap",
        currency_field="currency_id",
        help="Maximum ceiling on turnover rent payable per period",
    )
    audit_required = fields.Boolean(
        string="Annual CPA Audit Required",
        default=True,
        help="Requires certified auditor certificate at year-end true-up",
    )
    company_id = fields.Many2one(
        "res.company",
        related="lease_id.company_id",
        store=True,
        readonly=True,
    )
    currency_id = fields.Many2one(
        "res.currency",
        related="lease_id.currency_id",
        store=True,
        readonly=True,
    )

    @api.depends("breakpoint_type", "percent", "fixed_breakpoint_amount", "lease_id.rent_annual")
    def _compute_breakpoint_amount(self):
        for clause in self:
            if clause.breakpoint_type == "fixed":
                clause.breakpoint_amount = clause.fixed_breakpoint_amount
            else:
                annual_rent = clause.lease_id.rent_annual or 0.0
                rate = clause.percent / 100.0 if clause.percent else 0.0
                clause.breakpoint_amount = (annual_rent / rate) if rate > 0 else 0.0

    @api.constrains("percent")
    def _check_percent(self):
        for clause in self:
            if clause.percent <= 0 or clause.percent > 100:
                raise ValidationError(_("Turnover percentage must be between 0% and 100%."))
