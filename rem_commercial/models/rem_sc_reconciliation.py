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
from odoo import api, fields, models, _
from odoo.exceptions import UserError


class RemScReconciliation(models.Model):
    _name = "rem.sc.reconciliation"
    _description = "Service Charge Year-End Reconciliation & True-Up"
    _order = "year desc, id desc"
    _inherit = ["mail.thread", "mail.activity.mixin"]

    name = fields.Char(
        string="Reconciliation Ref",
        required=True,
        copy=False,
        default=lambda self: self.env["ir.sequence"].next_by_code("rem.sc.reconciliation") or "New",
        tracking=True,
    )
    budget_id = fields.Many2one(
        "rem.sc.budget",
        string="Approved Budget",
        required=True,
        tracking=True,
    )
    building_id = fields.Many2one(
        "rem.building",
        related="budget_id.building_id",
        store=True,
        readonly=True,
    )
    year = fields.Integer(
        string="Reconciliation Year",
        related="budget_id.year",
        store=True,
        readonly=True,
    )
    date = fields.Date(
        string="Reconciliation Date",
        default=fields.Date.context_today,
        required=True,
        tracking=True,
    )
    actual_total = fields.Monetary(
        string="Actual Recoverable Expenses",
        currency_field="currency_id",
        compute="_compute_actual_and_billed_totals",
        store=True,
        tracking=True,
    )
    billed_total = fields.Monetary(
        string="Total On-Account Billed",
        currency_field="currency_id",
        compute="_compute_actual_and_billed_totals",
        store=True,
        tracking=True,
    )
    net_variance = fields.Monetary(
        string="Net Portfolio Variance",
        currency_field="currency_id",
        compute="_compute_net_variance",
        store=True,
    )
    line_ids = fields.One2many(
        "rem.sc.reconciliation.line",
        "reconciliation_id",
        string="Tenant Reconciliations",
    )
    state = fields.Selection([
        ("draft", "Draft"),
        ("computed", "Computed"),
        ("posted", "Posted"),
    ], string="Status", default="draft", required=True, tracking=True)
    company_id = fields.Many2one(
        "res.company",
        related="budget_id.company_id",
        store=True,
        readonly=True,
    )
    currency_id = fields.Many2one(
        "res.currency",
        related="budget_id.currency_id",
        store=True,
        readonly=True,
    )

    @api.depends("line_ids.billed", "line_ids.actual_share")
    def _compute_actual_and_billed_totals(self):
        for rec in self:
            rec.actual_total = sum(rec.line_ids.mapped("actual_share"))
            rec.billed_total = sum(rec.line_ids.mapped("billed"))

    @api.depends("actual_total", "billed_total")
    def _compute_net_variance(self):
        for rec in self:
            rec.net_variance = (rec.actual_total or 0.0) - (rec.billed_total or 0.0)

    def action_compute(self):
        self.ensure_one()
        self.line_ids.unlink()

        year_start = date(self.year, 1, 1)
        year_end = date(self.year, 12, 31)
        days_in_year = (year_end - year_start).days + 1

        # 1. Calculate actual recoverable expenses from analytic lines or budget lines
        actual_pool = 0.0
        sc_categories = self.env["rem.sc.category"].search([("recoverable", "=", True)])
        analytic_accounts = sc_categories.mapped("analytic_account_id")

        if analytic_accounts:
            domain = [
                ("account_id", "in", analytic_accounts.ids),
                ("date", ">=", year_start),
                ("date", "<=", year_end),
            ]
            analytic_lines = self.env["account.analytic.line"].search(domain)
            actual_pool = abs(sum(analytic_lines.mapped("amount")))

        # If no analytic lines recorded yet, fall back to approved budget total as base
        if actual_pool == 0.0:
            actual_pool = self.budget_id.total

        # 2. Get apportionment shares per unit
        shares = self.budget_id.key_id._get_shares(year_end)

        # 3. Find all leases that occupied units in this building during this year
        building_units = self.env["rem.unit"].search([("building_id", "=", self.building_id.id)])
        lease_units = self.env["rem.lease.unit"].search([
            ("unit_id", "in", building_units.ids),
            ("lease_id.date_start", "<=", year_end),
            ("lease_id.date_end", ">=", year_start),
            ("lease_id.state", "in", ("active", "notice", "closed", "terminated")),
        ])

        lines_to_create = []
        for lu in lease_units:
            lease = lu.lease_id
            unit_share = shares.get(lu.unit_id.id, 0.0)
            if unit_share <= 0.0:
                continue

            # Time weighting: overlap between lease period and reconciliation year
            start_effective = max(lease.date_start, year_start)
            end_effective = min(lease.date_end, year_end)
            occupied_days = max(0, (end_effective - start_effective).days + 1)
            time_weight = occupied_days / float(days_in_year)

            # Actual tenant share
            actual_share = actual_pool * unit_share * time_weight

            # Billed on-account service charge amount for this lease in the year
            # Check posted customer invoices
            billed_moves = self.env["account.move"].search([
                ("partner_id", "=", lease.tenant_id.id),
                ("move_type", "=", "out_invoice"),
                ("invoice_date", ">=", year_start),
                ("invoice_date", "<=", year_end),
                ("state", "=", "posted"),
            ])
            billed_amount = 0.0
            for move in billed_moves:
                for ml in move.invoice_line_ids:
                    if "service charge" in (ml.name or "").lower():
                        billed_amount += ml.price_subtotal

            # If no invoices yet, estimate based on budget share * time_weight
            if billed_amount == 0.0:
                billed_amount = self.budget_id.total * unit_share * time_weight

            balance = actual_share - billed_amount

            lines_to_create.append({
                "reconciliation_id": self.id,
                "lease_id": lease.id,
                "unit_id": lu.unit_id.id,
                "share_percent": unit_share * 100.0,
                "days_occupied": occupied_days,
                "billed": billed_amount,
                "actual_share": actual_share,
                "balance": balance,
            })

        if lines_to_create:
            self.env["rem.sc.reconciliation.line"].create(lines_to_create)

        self.write({"state": "computed"})
        return True

    def action_post(self):
        self.ensure_one()
        if not self.line_ids:
            raise UserError(self.env._("No reconciliation lines found to post."))

        prod = self.env.ref("rem_commercial.product_service_charge", raise_if_not_found=False)
        if not prod:
            prod = self.env["product.product"].search([("default_code", "=", "SC_RECON")], limit=1)

        for line in self.line_ids.filtered(lambda l: not l.move_id and abs(l.balance) > 0.01):
            partner = line.lease_id.tenant_id
            if line.balance > 0:
                # Tenant owes additional balance -> out_invoice
                move_vals = {
                    "move_type": "out_invoice",
                    "partner_id": partner.id,
                    "invoice_date": fields.Date.context_today(self),
                    "invoice_origin": f"{self.name} - Unit {line.unit_id.name}",
                    "company_id": self.company_id.id,
                    "invoice_line_ids": [(0, 0, {
                        "product_id": prod.id if prod else False,
                        "name": f"Service Charge Year-End Reconciliation True-Up {self.year}",
                        "quantity": 1.0,
                        "price_unit": line.balance,
                    })],
                }
            else:
                # Landlord owes refund -> out_refund
                move_vals = {
                    "move_type": "out_refund",
                    "partner_id": partner.id,
                    "invoice_date": fields.Date.context_today(self),
                    "invoice_origin": f"{self.name} - Unit {line.unit_id.name}",
                    "company_id": self.company_id.id,
                    "invoice_line_ids": [(0, 0, {
                        "product_id": prod.id if prod else False,
                        "name": f"Service Charge Year-End Credit / Refund {self.year}",
                        "quantity": 1.0,
                        "price_unit": abs(line.balance),
                    })],
                }
            move = self.env["account.move"].create(move_vals)
            line.move_id = move.id

        self.write({"state": "posted"})
        return True
