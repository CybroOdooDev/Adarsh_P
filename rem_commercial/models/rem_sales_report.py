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

from dateutil.relativedelta import relativedelta
from odoo import api, fields, models, _
from odoo.exceptions import UserError


class RemSalesReport(models.Model):
    _name = "rem.sales.report"
    _description = "Retail Tenant Periodic Sales Report"
    _order = "period_end desc, id desc"
    _inherit = ["mail.thread", "mail.activity.mixin"]

    name = fields.Char(
        string="Report Number",
        required=True,
        copy=False,
        default=lambda self: self.env["ir.sequence"].next_by_code("rem.sales.report") or "New",
        tracking=True,
    )
    lease_id = fields.Many2one(
        "rem.lease",
        string="Tenancy Lease",
        required=True,
        index=True,
        tracking=True,
    )
    tenant_id = fields.Many2one(
        "res.partner",
        related="lease_id.tenant_id",
        store=True,
        string="Tenant",
        readonly=True,
    )
    period_start = fields.Date(
        required=True,
        tracking=True,
    )
    period_end = fields.Date(
        required=True,
        tracking=True,
    )
    gross_sales = fields.Monetary(
        string="Gross Sales Revenue",
        required=True,
        currency_field="currency_id",
        tracking=True,
    )
    deductions = fields.Monetary(
        string="Permitted Deductions",
        default=0.0,
        currency_field="currency_id",
        help="Returns, refunds, statutory sales taxes or excluded category revenue",
        tracking=True,
    )
    net_sales = fields.Monetary(
        string="Certified Net Sales",
        compute="_compute_net_sales",
        store=True,
        currency_field="currency_id",
    )
    submitted_via = fields.Selection([
        ("portal", "Tenant Portal"),
        ("manual", "Back-Office / POS Import"),
    ], string="Submission Channel", default="manual", required=True)
    submitted_by_id = fields.Many2one(
        "res.partner",
        default=lambda self: self.env.user.partner_id,
    )
    attachment_ids = fields.Many2many(
        "ir.attachment",
        "rem_sales_report_attachment_rel",
        "report_id",
        "attachment_id",
        string="Sales Certificates / Audit Documents",
    )
    turnover_rent = fields.Monetary(
        string="Payable Turnover Rent",
        compute="_compute_turnover_rent",
        store=True,
        currency_field="currency_id",
        tracking=True,
    )
    invoice_id = fields.Many2one(
        "account.move",
        string="Turnover Rent Invoice",
        readonly=True,
        index=True,
    )
    state = fields.Selection([
        ("draft", "Draft"),
        ("submitted", "Submitted"),
        ("verified", "Verified"),
        ("audited", "Audited"),
        ("invoiced", "Invoiced"),
        ("cancelled", "Cancelled"),
    ], string="Status", default="draft", required=True, tracking=True)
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

    @api.depends("gross_sales", "deductions")
    def _compute_net_sales(self):
        for rep in self:
            rep.net_sales = max(0.0, (rep.gross_sales or 0.0) - (rep.deductions or 0.0))

    @api.depends("net_sales", "lease_id", "period_start", "period_end")
    def _compute_turnover_rent(self):
        for rep in self:
            clause = self.env["rem.turnover.clause"].search([
                ("lease_id", "=", rep.lease_id.id),
            ], limit=1)
            if not clause or not clause.percent:
                rep.turnover_rent = 0.0
                continue

            # Divisor for period breakpoint
            divisor = 12.0 if clause.report_frequency == "monthly" else 4.0
            period_breakpoint = (clause.breakpoint_amount or 0.0) / divisor
            eligible_sales = max(0.0, rep.net_sales - period_breakpoint)
            calculated_rent = eligible_sales * (clause.percent / 100.0)

            # Apply min and max rent bounds
            if clause.min_rent and calculated_rent < clause.min_rent:
                calculated_rent = clause.min_rent
            if clause.max_rent and calculated_rent > clause.max_rent:
                calculated_rent = clause.max_rent

            rep.turnover_rent = calculated_rent

    def action_submit(self):
        self.write({"state": "submitted"})

    def action_verify(self):
        self.write({"state": "verified"})

    def action_audit(self):
        self.write({"state": "audited"})

    def action_reset_draft(self):
        for rep in self:
            if rep.state == "invoiced":
                raise UserError(self.env._("Cannot reset an already invoiced sales report."))
            rep.write({"state": "submitted"})

    def action_cancel(self):
        self.write({"state": "cancelled"})

    def action_invoice(self):
        self.ensure_one()
        if self.invoice_id:
            raise UserError(self.env._("An invoice has already been generated for this sales report."))
        if self.turnover_rent <= 0:
            clause = self.env["rem.turnover.clause"].search([
                ("lease_id", "=", self.lease_id.id),
            ], limit=1)
            if not clause:
                raise UserError(
                    self.env._(
                        "Turnover rent is 0.00 because no Turnover Rent Clause is configured on Lease '%(lease)s'.\n\n"
                        "To resolve: Open Lease '%(lease)s', go to the 'Turnover Rent' tab, and add a Turnover Clause.",
                        lease=self.lease_id.name,
                    )
                )
            divisor = 12.0 if clause.report_frequency == "monthly" else 4.0
            period_breakpoint = (clause.breakpoint_amount or 0.0) / divisor
            raise UserError(
                _("Turnover rent amount is zero; no invoice needed.\n\n"
                  "Calculation Breakdown:\n"
                  "• Gross Sales Revenue: %(gross)s\n"
                  "• Permitted Deductions: %(deductions)s\n"
                  "• Certified Net Sales: %(net)s\n"
                  "• Period Breakpoint (Sales Threshold): %(breakpoint)s\n"
                  "• Turnover Rate: %(percent)s%%\n\n"
                  "Since Certified Net Sales (%(net)s) did not exceed the required sales threshold (%(breakpoint)s), "
                  "the eligible turnover sales are 0.00 and no turnover rent is owed for this period.\n\n"
                  "How to bill turnover rent:\n"
                  "1. If you want turnover rent on all sales without a threshold, set Breakpoint Type to 'Fixed Breakpoint' with 0.00 on the lease.\n"
                  "2. Or enter gross sales higher than the threshold (%(breakpoint)s).\n"
                  "3. Or configure a 'Minimum Guaranteed Additional Rent' on the lease turnover clause.") % {
                    'gross': f"{self.gross_sales:,.2f}",
                    'deductions': f"{self.deductions:,.2f}",
                    'net': f"{self.net_sales:,.2f}",
                    'breakpoint': f"{period_breakpoint:,.2f}",
                    'percent': clause.percent,
                }
            )

        prod = self.env.ref("rem_commercial.product_turnover_rent", raise_if_not_found=False)
        if not prod:
            prod = self.env["product.product"].search([("default_code", "=", "TURNOVER_RENT")], limit=1)

        move_vals = {
            "move_type": "out_invoice",
            "partner_id": self.lease_id.tenant_id.id,
            "invoice_date": fields.Date.context_today(self),
            "invoice_origin": f"{self.name} - Lease {self.lease_id.name}",
            "company_id": self.company_id.id,
            "invoice_line_ids": [(0, 0, {
                "product_id": prod.id if prod else False,
                "name": f"Turnover Rent ({self.period_start} to {self.period_end})",
                "quantity": 1.0,
                "price_unit": self.turnover_rent,
            })],
        }
        move = self.env["account.move"].create(move_vals)
        self.write({
            "invoice_id": move.id,
            "state": "invoiced",
        })
        action = self.env["ir.actions.actions"]._for_xml_id("account.action_move_out_invoice_type")
        action["views"] = [(False, "form")]
        action["res_id"] = move.id
        return action

    @api.model
    def _cron_missing_reports(self):
        """Cron that detects active retail leases missing their sales reports for the last period."""
        today = fields.Date.context_today(self)
        last_month_end = today.replace(day=1) - relativedelta(days=1)
        last_month_start = last_month_end.replace(day=1)

        retail_clauses = self.env["rem.turnover.clause"].search([
            ("lease_id.state", "=", "active"),
        ])
        for clause in retail_clauses:
            lease = clause.lease_id
            existing = self.search([
                ("lease_id", "=", lease.id),
                ("period_start", "<=", last_month_end),
                ("period_end", ">=", last_month_start),
            ], limit=1)
            if not existing and lease.user_id:
                lease.activity_schedule(
                    "mail.mail_activity_data_todo",
                    summary="Missing Turnover Sales Report",
                    note=f"Tenant {lease.tenant_id.name} has not submitted their sales report for {last_month_start} to {last_month_end}.",
                    user_id=lease.user_id.id,
                )
