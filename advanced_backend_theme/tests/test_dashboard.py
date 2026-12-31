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
from datetime import date, timedelta

from odoo import fields
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.advanced_backend_theme.models.dashboard import (
    PERIODS,
    chart_buckets,
    period_bounds,
    previous_bounds,
)


@tagged("post_install", "-at_install")
class TestDashboardPeriods(TransactionCase):

    def test_period_bounds(self):
        today = date(2026, 3, 18)  # a Wednesday
        self.assertEqual(period_bounds("today", today), (today, today))
        self.assertEqual(period_bounds("yesterday", today), (date(2026, 3, 17),) * 2)
        self.assertEqual(period_bounds("last_7_days", today), (date(2026, 3, 12), today))
        self.assertEqual(period_bounds("this_month", today), (date(2026, 3, 1), date(2026, 3, 31)))
        self.assertEqual(period_bounds("last_month", today), (date(2026, 2, 1), date(2026, 2, 28)))
        self.assertEqual(period_bounds("this_year", today), (date(2026, 1, 1), date(2026, 12, 31)))

    def test_previous_period(self):
        self.assertEqual(previous_bounds("this_month", date(2026, 3, 1), date(2026, 3, 31)),
                         (date(2026, 2, 1), date(2026, 2, 28)))
        self.assertEqual(previous_bounds("this_year", date(2026, 1, 1), date(2026, 12, 31)),
                         (date(2025, 1, 1), date(2025, 12, 31)))
        self.assertEqual(previous_bounds("last_7_days", date(2026, 3, 12), date(2026, 3, 18)),
                         (date(2026, 3, 5), date(2026, 3, 11)))
        self.assertEqual(previous_bounds("today", date(2026, 3, 18), date(2026, 3, 18)),
                         (date(2026, 3, 17), date(2026, 3, 17)))

    def test_chart_buckets(self):
        granularity, buckets = chart_buckets("this_year", date(2026, 1, 1), date(2026, 12, 31))
        self.assertEqual(granularity, "month")
        self.assertEqual(len(buckets), 12)
        self.assertEqual(buckets[1], (date(2026, 2, 1), date(2026, 2, 28)))

        granularity, buckets = chart_buckets("last_7_days", date(2026, 3, 12), date(2026, 3, 18))
        self.assertEqual(granularity, "day")
        self.assertEqual(len(buckets), 7)

        # Weeks run Monday to Sunday, cut at the ends of the month.
        granularity, buckets = chart_buckets("this_month", date(2026, 3, 1), date(2026, 3, 31))
        self.assertEqual(granularity, "week")
        self.assertEqual(buckets[0], (date(2026, 3, 1), date(2026, 3, 1)))
        self.assertEqual(buckets[1], (date(2026, 3, 2), date(2026, 3, 8)))
        self.assertEqual(buckets[-1], (date(2026, 3, 30), date(2026, 3, 31)))
        days = sum((last - first).days + 1 for first, last in buckets)
        self.assertEqual(days, 31)


@tagged("post_install", "-at_install")
class TestDashboard(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.user = new_test_user(cls.env, login="mbt_dash_user", groups="base.group_user")
        cls.colleague = new_test_user(cls.env, login="mbt_dash_colleague", groups="base.group_user")
        cls.admin = cls.env.ref("base.user_admin")
        cls.today = fields.Date.context_today(cls.user)
        cls.partner = cls.env["res.partner"].create({"name": "Dashboard customer"})

    def _schedule(self, user, deadline):
        self.partner.activity_schedule(
            "mail.mail_activity_data_todo", date_deadline=deadline, user_id=user.id,
        )

    def _data(self, user, period="this_month"):
        return self.env["mbt.dashboard"].with_user(user).get_data(period)

    def _item(self, data, key):
        return next(item for item in data["my_day"] if item["key"] == key)

    def test_my_day_counts_only_the_users_own_activities(self):
        yesterday = self.today - timedelta(days=1)
        self._schedule(self.user, yesterday)
        self._schedule(self.user, yesterday)
        self._schedule(self.user, self.today)
        self._schedule(self.user, self.today + timedelta(days=3))
        self._schedule(self.user, self.today + timedelta(days=30))
        self._schedule(self.colleague, yesterday)

        data = self._data(self.user)
        self.assertEqual(self._item(data, "overdue")["count"], 2)
        self.assertEqual(self._item(data, "today")["count"], 1)
        self.assertEqual(self._item(data, "next_7_days")["count"], 1)
        # Each item opens exactly the records it counted.
        Activity = self.env["mail.activity"].with_user(self.user)
        for key in ("overdue", "today", "next_7_days"):
            item = self._item(data, key)
            with self.subTest(key=key):
                self.assertEqual(Activity.search_count(item["action"]["domain"]), item["count"])
        self.assertEqual(self._item(self._data(self.colleague), "overdue")["count"], 1)

    def test_unread_messages_open_discuss(self):
        item = self._item(self._data(self.user), "messages")
        self.assertEqual(item["action"], {"client_tag": "mail.action_discuss"})

    def test_sections_follow_access_rights(self):
        data = self._data(self.user)
        kpi_keys = {kpi["key"] for kpi in data["kpis"]}
        can_read_moves = "account.move" in self.env and \
            self.env["account.move"].with_user(self.user).has_access("read")
        can_read_sales = "sale.order" in self.env and \
            self.env["sale.order"].with_user(self.user).has_access("read")
        self.assertEqual("invoiced" in kpi_keys, can_read_moves)
        self.assertEqual(data["cash"] is not None, can_read_moves)
        self.assertEqual("sales" in kpi_keys, can_read_sales)
        self.assertEqual(data["currency_id"], self.env.company.currency_id.id)
        # Quick actions only for what the user may create.
        for quick in data["quick_actions"]:
            with self.subTest(quick=quick["key"]):
                self.assertTrue(self.env[quick["res_model"]].with_user(self.user).has_access("create"))

    def test_every_period(self):
        for period in PERIODS:
            with self.subTest(period=period):
                data = self._data(self.admin, period)
                self.assertEqual(data["period"]["key"], period)
                if data["revenue"]:
                    self.assertTrue(data["revenue"]["buckets"])
        # An unknown period falls back to this month.
        self.assertEqual(self._data(self.admin, "forever")["period"]["key"], "this_month")

    def test_returned_domains_hold_no_date_objects(self):
        # They travel back to the browser as JSON.
        data = self._data(self.admin)
        actions = [item["action"] for item in data["my_day"]] + [kpi["action"] for kpi in data["kpis"]]
        for action in actions:
            for leaf in action.get("domain", []):
                self.assertIsInstance(leaf[2], (str, int, bool, list, tuple))

    def test_invoice_figures(self):
        if "account.move" not in self.env:
            self.skipTest("Invoicing is not installed")
        income = self.env["account.account"].search([
            ("account_type", "=", "income"), ("company_ids", "in", self.env.company.id),
        ], limit=1)
        if not income or not self.env["account.journal"].search([("type", "=", "sale")], limit=1):
            self.skipTest("No chart of accounts")
        customer = self.env["res.partner"].create({"name": "Late Payer"})

        def invoice(amount, invoice_date, due):
            move = self.env["account.move"].create({
                "move_type": "out_invoice", "partner_id": customer.id,
                "invoice_date": invoice_date, "invoice_date_due": due,
                "invoice_line_ids": [(0, 0, {
                    "name": "Service", "quantity": 1, "price_unit": amount,
                    "account_id": income.id, "tax_ids": [(6, 0, [])],
                })],
            })
            move.action_post()
            return move

        before = self._data(self.admin)
        late = invoice(1000, self.today, self.today - timedelta(days=10))
        invoice(500, self.today, self.today + timedelta(days=5))
        after = self._data(self.admin)

        def kpi(data, key):
            return next(k for k in data["kpis"] if k["key"] == key)

        currency = self.env.company.currency_id
        self.assertTrue(currency.is_zero(kpi(after, "invoiced")["amount"] - kpi(before, "invoiced")["amount"] - 1500))
        self.assertTrue(currency.is_zero(kpi(after, "to_collect")["overdue"] - kpi(before, "to_collect")["overdue"] - 1000))
        self.assertTrue(currency.is_zero(after["cash"]["in"]["amount"] - before["cash"]["in"]["amount"] - 1500))
        overdue_domain = kpi(after, "to_collect")["overdue_action"]["domain"]
        self.assertIn(late, self.env["account.move"].search(overdue_domain))
        for row in after["overdue_invoices"]:
            self.assertGreater(row["days_late"], 0)
        top = {c["partner_id"]: c["amount"] for c in after["top_customers"]}
        if customer.id in top:
            self.assertTrue(currency.is_zero(top[customer.id] - 1500))
        self.assertTrue(currency.is_zero(after["revenue"]["total"] - before["revenue"]["total"] - 1500))
