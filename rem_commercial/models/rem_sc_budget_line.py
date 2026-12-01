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


class RemScBudgetLine(models.Model):
    _name = "rem.sc.budget.line"
    _description = "Service Charge Budget Line"
    _order = "category_id asc, id asc"

    budget_id = fields.Many2one(
        "rem.sc.budget",
        string="Budget",
        required=True,
        ondelete="cascade",
        index=True,
    )
    category_id = fields.Many2one(
        "rem.sc.category",
        string="Expense Category",
        required=True,
    )
    amount = fields.Monetary(
        string="Budgeted Amount",
        required=True,
        currency_field="currency_id",
    )
    currency_id = fields.Many2one(
        "res.currency",
        related="budget_id.currency_id",
        store=True,
        readonly=True,
    )
    notes = fields.Char(string="Notes / Basis")
