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


class RemScBudget(models.Model):
    _name = "rem.sc.budget"
    _description = "Service Charge Annual Operating Budget"
    _order = "year desc, id desc"
    _inherit = ["mail.thread", "mail.activity.mixin"]

    name = fields.Char(string="Budget Title", required=True, tracking=True)
    building_id = fields.Many2one(
        "rem.building",
        string="Building",
        required=True,
        tracking=True,
    )
    year = fields.Integer(
        string="Budget Year",
        default=lambda self: date.today().year,
        required=True,
        tracking=True,
    )
    key_id = fields.Many2one(
        "rem.sc.key",
        string="Apportionment Key",
        required=True,
        domain="[('building_id', '=', building_id)]",
        tracking=True,
    )
    billing_frequency = fields.Selection([
        ("monthly", "Monthly (12 Instalments)"),
        ("quarterly", "Quarterly (4 Instalments)"),
        ("annual", "Annual Single Payment"),
    ], string="Billing Frequency", default="quarterly", required=True)
    line_ids = fields.One2many(
        "rem.sc.budget.line",
        "budget_id",
        string="Budget Expenditure Lines",
    )
    total = fields.Monetary(
        string="Total Approved Budget",
        compute="_compute_total",
        store=True,
        currency_field="currency_id",
        tracking=True,
    )
    state = fields.Selection([
        ("draft", "Draft"),
        ("approved", "Approved"),
        ("closed", "Closed"),
    ], string="Status", default="draft", required=True, tracking=True)
    company_id = fields.Many2one(
        "res.company",
        related="building_id.company_id",
        store=True,
        readonly=True,
    )
    currency_id = fields.Many2one(
        "res.currency",
        related="building_id.company_id.currency_id",
        store=True,
        readonly=True,
    )

    @api.depends("line_ids.amount")
    def _compute_total(self):
        for budget in self:
            budget.total = sum(budget.line_ids.mapped("amount"))

    def action_approve(self):
        self.ensure_one()
        if not self.line_ids:
            raise UserError(_("Cannot approve budget with no expense lines."))
        if self.total <= 0:
            raise UserError(_("Total budget amount must be greater than zero."))

        shares = self.key_id._get_shares()
        if not shares:
            raise UserError(_("No unit shares calculated by apportionment key '%s'.") % self.key_id.name)

        # Create or update on-account service charge on active leases in this building
        building_units = self.env["rem.unit"].search([("building_id", "=", self.building_id.id)])
        lease_units = self.env["rem.lease.unit"].search([
            ("unit_id", "in", building_units.ids),
            ("lease_id.state", "in", ("active", "notice")),
        ])

        for lu in lease_units:
            lease = lu.lease_id
            unit_share = shares.get(lu.unit_id.id, 0.0)
            if unit_share <= 0:
                continue
            annual_unit_sc = self.total * unit_share

            # Add to lease charge lines
            prod = self.env.ref("rem_commercial.product_service_charge", raise_if_not_found=False)
            if not prod:
                prod = self.env["product.product"].search([("default_code", "=", "SC_ON_ACCOUNT")], limit=1)

            if prod:
                charge_vals = {
                    "lease_id": lease.id,
                    "charge_type_id": prod.id,
                    # The lease treats this as an annual amount and bills it
                    # across its own rent periods ("same_as_rent").
                    "frequency": "same_as_rent",
                    "amount": annual_unit_sc,
                }
                existing_charge = self.env["rem.lease.charge"].search([
                    ("lease_id", "=", lease.id),
                    ("charge_type_id", "=", prod.id),
                ], limit=1)
                if existing_charge:
                    existing_charge.write(charge_vals)
                else:
                    self.env["rem.lease.charge"].create(charge_vals)

        self.write({"state": "approved"})

    def action_close(self):
        self.write({"state": "closed"})

    def action_reset_draft(self):
        self.write({"state": "draft"})
