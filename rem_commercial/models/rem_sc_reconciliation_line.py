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


class RemScReconciliationLine(models.Model):
    _name = "rem.sc.reconciliation.line"
    _description = "Service Charge Tenant Reconciliation Line"
    _order = "unit_id asc, id asc"

    reconciliation_id = fields.Many2one(
        "rem.sc.reconciliation",
        string="Reconciliation",
        required=True,
        ondelete="cascade",
        index=True,
    )
    lease_id = fields.Many2one(
        "rem.lease",
        string="Tenancy Lease",
        required=True,
        index=True,
    )
    unit_id = fields.Many2one(
        "rem.unit",
        string="Property Unit",
        required=True,
        index=True,
    )
    share_percent = fields.Float(
        string="Apportionment Share (%)",
        digits=(6, 3),
    )
    days_occupied = fields.Integer(string="Days Occupied in Year")
    billed = fields.Monetary(
        string="Billed On-Account",
        currency_field="currency_id",
    )
    actual_share = fields.Monetary(
        string="Actual Pro-Rata Share",
        currency_field="currency_id",
    )
    balance = fields.Monetary(
        string="Balancing Variance",
        currency_field="currency_id",
        help="Positive means tenant owes balancing payment; negative means tenant is owed refund credit",
    )
    move_id = fields.Many2one(
        "account.move",
        string="Balancing Move",
        readonly=True,
        index=True,
    )
    currency_id = fields.Many2one(
        "res.currency",
        related="reconciliation_id.currency_id",
        store=True,
        readonly=True,
    )
