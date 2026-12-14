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


class RemScCategory(models.Model):
    _name = "rem.sc.category"
    _description = "Service Charge Category"
    _order = "name asc"

    name = fields.Char(string="Category Name", required=True)
    code = fields.Char(string="Category Code")
    recoverable = fields.Boolean(
        string="Recoverable from Tenants",
        default=True,
        help="Whether actual expenses in this category are apportionable to leaseholders",
    )
    cap_percent = fields.Float(
        string="Statutory / Contractual Cap (%)",
        help="Maximum recovery markup or year-on-year increase limit allowed by law or contract",
    )
    analytic_account_id = fields.Many2one(
        "account.analytic.account",
        string="Analytic Account",
        help="Analytic account used to track actual operational expenses for this category",
    )
    product_id = fields.Many2one(
        "product.product",
        string="Billing Product",
        help="Product used on on-account invoices and year-end reconciliation balancing invoices",
    )
    company_id = fields.Many2one(
        "res.company",
        string="Company",
        default=lambda self: self.env.company,
    )
    active = fields.Boolean(default=True)
