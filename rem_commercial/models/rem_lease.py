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

from odoo import api, fields, models


class RemLease(models.Model):
    _inherit = "rem.lease"

    turnover_clause_ids = fields.One2many(
        "rem.turnover.clause",
        "lease_id",
        string="Turnover Clauses",
    )
    sales_report_ids = fields.One2many(
        "rem.sales.report",
        "lease_id",
        string="Sales Reports",
    )
    turnover_clause_count = fields.Integer(
        string="Turnover Clauses Count",
        compute="_compute_commercial_counts",
    )
    sales_report_count = fields.Integer(
        string="Sales Reports Count",
        compute="_compute_commercial_counts",
    )

    @api.depends("turnover_clause_ids", "sales_report_ids")
    def _compute_commercial_counts(self):
        for lease in self:
            lease.turnover_clause_count = len(lease.turnover_clause_ids)
            lease.sales_report_count = len(lease.sales_report_ids)

    def action_view_sales_reports(self):
        self.ensure_one()
        return {
            "name": f"Sales Reports: {self.name}",
            "type": "ir.actions.act_window",
            "res_model": "rem.sales.report",
            "view_mode": "list,form",
            "domain": [("lease_id", "=", self.id)],
            "context": {"default_lease_id": self.id},
        }
