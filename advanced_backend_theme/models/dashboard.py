#############################################################################
#
#    Cybrosys Technologies Pvt. Ltd.
#
#    Copyright (C) 2026-TODAY Cybrosys Technologies(<https://www.cybrosys.com>)
#    Author: Cybrosys Techno Solutions (odoo@cybrosys.com)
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
#    If not, see <https://www.gnu.org/licenses/>.
#
#############################################################################
"""Figures for the home dashboard (static/src/webclient/dashboard).

Everything runs with the caller's own rights: a section is left out when its
app is not installed or the user cannot read its model, and record rules
limit what is counted. Amounts are in the current company's currency.
"""
from datetime import date, datetime, time, timedelta

from dateutil.relativedelta import relativedelta

from odoo import api, fields, models

PERIODS = ("today", "yesterday", "last_7_days", "this_month", "last_month", "this_year")
OPEN_PAYMENT_STATES = ("not_paid", "partial")


def period_bounds(period, today):
    """(first day, last day) of ``period``, both included."""
    if period == "today":
        return today, today
    if period == "yesterday":
        day = today - timedelta(days=1)
        return day, day
    if period == "last_7_days":
        return today - timedelta(days=6), today
    if period == "this_month":
        return today.replace(day=1), today.replace(day=1) + relativedelta(months=1, days=-1)
    if period == "last_month":
        first = today.replace(day=1) - relativedelta(months=1)
        return first, today.replace(day=1) - timedelta(days=1)
    if period == "this_year":
        return date(today.year, 1, 1), date(today.year, 12, 31)
    raise ValueError(period)


def previous_bounds(period, start, end):
    """The period just before (start, end), for comparisons."""
    if period in ("this_month", "last_month"):
        first = start - relativedelta(months=1)
        return first, start - timedelta(days=1)
    if period == "this_year":
        return date(start.year - 1, 1, 1), date(start.year - 1, 12, 31)
    length = (end - start).days + 1
    return start - timedelta(days=length), start - timedelta(days=1)


def chart_buckets(period, start, end):
    """(granularity, [(first day, last day)]): days for a week or less,
    weeks for a month, months for a year."""
    if period == "this_year":
        return "month", [
            (start.replace(month=m), start.replace(month=m) + relativedelta(months=1, days=-1))
            for m in range(1, 13)
        ]
    if (end - start).days < 7:
        return "day", [(start + timedelta(days=i),) * 2 for i in range((end - start).days + 1)]
    buckets, first = [], start
    while first <= end:
        last = min(first + timedelta(days=6 - first.weekday()), end)
        buckets.append((first, last))
        first = last + timedelta(days=1)
    return "week", buckets


class MbtDashboard(models.AbstractModel):
    _name = "mbt.dashboard"
    _description = "Backend Theme Home Dashboard"

    def _readable(self, model):
        return model in self.env and self.env[model].has_access("read")

    def _action(self, name, model, domain, context=None):
        return {"name": name, "res_model": model, "domain": domain, "context": context or {}}

    def _sum(self, model, domain, field):
        return sum(total for (total,) in self.env[model]._read_group(domain, aggregates=[f"{field}:sum"]))

    @api.model
    def get_data(self, period="this_month"):
        if period not in PERIODS:
            period = "this_month"
        today = fields.Date.context_today(self)
        start, end = period_bounds(period, today)
        prev_start, prev_end = previous_bounds(period, start, end)
        company = self.env.company
        ctx = {
            "today": today, "start": start, "end": end,
            "prev_start": prev_start, "prev_end": prev_end, "period": period,
        }
        return {
            "currency_id": company.currency_id.id,
            "today": fields.Date.to_string(today),
            "period": {
                "key": period,
                "date_from": fields.Date.to_string(start),
                "date_to": fields.Date.to_string(end),
            },
            "quick_actions": self._quick_actions(),
            "my_day": self._my_day(today),
            "kpis": self._kpis(ctx),
            "revenue": self._revenue(ctx),
            "top_customers": self._top_customers(ctx),
            "cash": self._cash(today),
            "overdue_invoices": self._overdue_invoices(today),
        }

    # ------------------------------------------------------------------
    # Sections
    # ------------------------------------------------------------------

    def _quick_actions(self):
        candidates = [
            ("quotation", "sale.order", self.env._("New Quotation"), "description", {}),
            ("invoice", "account.move", self.env._("New Invoice"), "receipt_long",
             {"default_move_type": "out_invoice"}),
            ("task", "project.task", self.env._("New Task"), "task", {}),
            ("lead", "crm.lead", self.env._("New Lead"), "person_add", {}),
            ("contact", "res.partner", self.env._("New Contact"), "contact_page", {}),
        ]
        return [
            {"key": key, "res_model": model, "label": label, "icon": icon, "context": context}
            for key, model, label, icon, context in candidates
            if model in self.env and self.env[model].has_access("create")
        ]

    def _my_day(self, today):
        env, uid = self.env, self.env.uid
        items = []
        if self._readable("mail.activity"):
            mine = [("user_id", "=", uid)]
            week_end = fields.Date.to_string(today + timedelta(days=7))
            today_str = fields.Date.to_string(today)
            for key, label, icon, domain in (
                ("overdue", env._("Overdue"), "error", [("date_deadline", "<", today_str)]),
                ("today", env._("Due today"), "today", [("date_deadline", "=", today_str)]),
                ("next_7_days", env._("Next 7 days"), "event_upcoming",
                 [("date_deadline", ">", today_str), ("date_deadline", "<=", week_end)]),
            ):
                domain = [*mine, *domain]
                items.append({
                    "key": key, "label": label, "icon": icon,
                    "count": env["mail.activity"].search_count(domain),
                    "action": self._action(label, "mail.activity", domain),
                })
        if self._readable("project.task"):
            domain = [("user_ids", "in", uid), ("is_closed", "=", False)]
            label = env._("My open tasks")
            items.append({
                "key": "tasks", "label": label, "icon": "task",
                "count": env["project.task"].search_count(domain),
                "action": self._action(label, "project.task", domain),
            })
        if self._readable("mail.notification"):
            items.append({
                "key": "messages", "label": env._("Unread messages"), "icon": "mail",
                "count": env["mail.notification"].search_count([
                    ("res_partner_id", "=", env.user.partner_id.id), ("is_read", "=", False),
                    ("notification_type", "=", "inbox"),
                ]),
                "action": {"client_tag": "mail.action_discuss"},
            })
        return items

    def _sales_total(self, domain):
        company = self.env.company
        today = fields.Date.context_today(self)
        return sum(
            currency._convert(subtotal, company.currency_id, company, today)
            for currency, subtotal in self.env["sale.order"]._read_group(
                domain, groupby=["currency_id"], aggregates=["amount_untaxed:sum"])
        )

    def _kpis(self, ctx):
        env, company = self.env, self.env.company
        kpis = []

        def datetime_range(start, end):
            return (fields.Datetime.to_string(datetime.combine(start, time.min)),
                    fields.Datetime.to_string(datetime.combine(end + timedelta(days=1), time.min)))

        if self._readable("sale.order"):
            confirmed = [("company_id", "=", company.id), ("state", "=", "sale")]
            dt_from, dt_to = datetime_range(ctx["start"], ctx["end"])
            prev_from, prev_to = datetime_range(ctx["prev_start"], ctx["prev_end"])
            domain = [*confirmed, ("date_order", ">=", dt_from), ("date_order", "<", dt_to)]
            amount = self._sales_total(domain)
            previous = self._sales_total([*confirmed, ("date_order", ">=", prev_from), ("date_order", "<", prev_to)])
            kpis.append({
                "key": "sales", "label": env._("Sales"), "icon": "shopping_bag",
                "amount": amount, "previous": previous,
                "change": round((amount - previous) / previous * 100) if previous else None,
                "note": env._("%s confirmed orders", env["sale.order"].search_count(domain)),
                "action": self._action(env._("Sales"), "sale.order", domain),
            })
        if self._readable("account.move"):
            posted_out = [
                ("company_id", "=", company.id), ("state", "=", "posted"),
                ("move_type", "in", ("out_invoice", "out_refund")),
            ]
            domain = [*posted_out, ("invoice_date", ">=", fields.Date.to_string(ctx["start"])),
                      ("invoice_date", "<=", fields.Date.to_string(ctx["end"]))]
            kpis.append({
                "key": "invoiced", "label": env._("Invoiced"), "icon": "receipt_long",
                "amount": self._sum("account.move", domain, "amount_untaxed_signed"),
                "note": env._("Posted customer invoices, without taxes"),
                "action": self._action(env._("Invoiced"), "account.move", domain),
            })
            open_invoices = [*posted_out, ("payment_state", "in", OPEN_PAYMENT_STATES)]
            overdue = [*open_invoices, ("invoice_date_due", "<", fields.Date.to_string(ctx["today"]))]
            kpis.append({
                "key": "to_collect", "label": env._("To collect"), "icon": "account_balance",
                "amount": self._sum("account.move", open_invoices, "amount_residual_signed"),
                "overdue": self._sum("account.move", overdue, "amount_residual_signed"),
                "note": env._("%s open invoices", env["account.move"].search_count(open_invoices)),
                "action": self._action(env._("To collect"), "account.move", open_invoices),
                "overdue_action": self._action(env._("Overdue invoices"), "account.move", overdue),
            })
        if self._readable("sale.order"):
            domain = [("company_id", "=", company.id), ("state", "in", ("draft", "sent"))]
            sent = env["sale.order"].search_count([*domain, ("state", "=", "sent")])
            kpis.append({
                "key": "quotations", "label": env._("Open quotations"), "icon": "description",
                "amount": self._sales_total(domain),
                "note": env._("%s waiting for the customer", sent),
                "action": self._action(env._("Open quotations"), "sale.order", domain),
            })
        return kpis

    def _invoiced_domain(self, start, end):
        return [
            ("company_id", "=", self.env.company.id), ("state", "=", "posted"),
            ("move_type", "in", ("out_invoice", "out_refund")),
            ("invoice_date", ">=", fields.Date.to_string(start)),
            ("invoice_date", "<=", fields.Date.to_string(end)),
        ]

    def _revenue(self, ctx):
        if not self._readable("account.move"):
            return None
        groups = self.env["account.move"]._read_group(
            self._invoiced_domain(ctx["start"], ctx["end"]),
            groupby=["invoice_date:day"], aggregates=["amount_untaxed_signed:sum"],
        )
        # Days come back as dates (or datetimes, depending on the version).
        by_day = [
            (day.date() if isinstance(day, datetime) else day, amount)
            for day, amount in groups if day
        ]
        granularity, ranges = chart_buckets(ctx["period"], ctx["start"], ctx["end"])
        buckets = []
        for first, last in ranges:
            buckets.append({
                "amount": sum(amount for day, amount in by_day if first <= day <= last),
                "current": first <= ctx["today"] <= last,
                "date_from": fields.Date.to_string(first),
                "date_to": fields.Date.to_string(last),
            })
        return {
            "granularity": granularity,
            "buckets": buckets,
            "total": sum(b["amount"] for b in buckets),
        }

    def _top_customers(self, ctx):
        if not self._readable("account.move"):
            return None
        groups = self.env["account.move"]._read_group(
            [*self._invoiced_domain(ctx["start"], ctx["end"]), ("partner_id", "!=", False)],
            groupby=["partner_id"], aggregates=["amount_untaxed_signed:sum"],
            order="amount_untaxed_signed:sum desc", limit=5,
        )
        return [
            {"partner_id": partner.id, "name": partner.display_name, "amount": amount}
            for partner, amount in groups
        ]

    def _cash(self, today):
        if not self._readable("account.move"):
            return None
        horizon = fields.Date.to_string(today + timedelta(days=30))
        today_str = fields.Date.to_string(today)
        company = self.env.company
        result = {}
        for key, move_types, sign in (("in", ("out_invoice", "out_refund"), 1),
                                      ("out", ("in_invoice", "in_refund"), -1)):
            domain = [
                ("company_id", "=", company.id), ("state", "=", "posted"),
                ("move_type", "in", move_types), ("payment_state", "in", OPEN_PAYMENT_STATES),
                ("invoice_date_due", "<=", horizon),
            ]
            overdue = [*domain, ("invoice_date_due", "<", today_str)]
            result[key] = {
                "amount": sign * self._sum("account.move", domain, "amount_residual_signed"),
                "count": self.env["account.move"].search_count(domain),
                "overdue": sign * self._sum("account.move", overdue, "amount_residual_signed"),
                "action": self._action(
                    self.env._("Due in the next 30 days"), "account.move", domain),
            }
        result["net"] = result["in"]["amount"] - result["out"]["amount"]
        return result

    def _overdue_invoices(self, today):
        if not self._readable("account.move"):
            return None
        invoices = self.env["account.move"].search([
            ("company_id", "=", self.env.company.id), ("state", "=", "posted"),
            ("move_type", "=", "out_invoice"), ("payment_state", "in", OPEN_PAYMENT_STATES),
            ("invoice_date_due", "<", fields.Date.to_string(today)),
        ], order="invoice_date_due asc, id asc", limit=5)
        return [
            {
                "id": invoice.id,
                "name": invoice.name,
                "partner": invoice.partner_id.display_name,
                "amount": invoice.amount_residual_signed,
                "days_late": (today - invoice.invoice_date_due).days,
            }
            for invoice in invoices
        ]
