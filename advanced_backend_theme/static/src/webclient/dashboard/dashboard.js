import { Component, onWillStart, proxy, useProps, usePlugin } from "@odoo/owl";
import { formatCurrency } from "@web/core/currency";
import { deserializeDate, formatDate } from "@web/core/l10n/dates";
import { _t } from "@web/core/l10n/translation";
import { ORM } from "@web/core/orm_plugin";
import { registry } from "@web/core/registry";
import { browser } from "@web/core/browser/browser";
import { user } from "@web/core/user";
import { useService } from "@web/core/utils/hooks";
import { standardActionServiceProps } from "@web/webclient/actions/action_plugin";

const PERIOD_STORAGE_KEY = "advanced_backend_theme.dashboard_period";

/**
 * Home dashboard: the user's day (activities, tasks, messages), sales and
 * invoicing figures for a chosen period, cash due in the next 30 days and
 * the oldest unpaid invoices. Figures come from mbt.dashboard.get_data,
 * which runs with the user's own rights and leaves out what they can't read.
 */
export class Dashboard extends Component {
    static template = "advanced_backend_theme.Dashboard";
    props = useProps({ ...standardActionServiceProps });

    setup() {
        this.orm = usePlugin(ORM);
        this.actionService = useService("action");
        this.periods = [
            { key: "today", label: _t("Today") },
            { key: "yesterday", label: _t("Yesterday") },
            { key: "last_7_days", label: _t("Last 7 days") },
            { key: "this_month", label: _t("This month") },
            { key: "last_month", label: _t("Last month") },
            { key: "this_year", label: _t("This year") },
        ];
        this.cashFlows = [
            {
                key: "in",
                icon: "south_east",
                label: _t("Money coming in"),
                countLabel: (count) => _t("%s customer invoices", count),
            },
            {
                key: "out",
                icon: "north_east",
                label: _t("Money going out"),
                countLabel: (count) => _t("%s vendor bills", count),
            },
        ];
        const stored = browser.localStorage.getItem(PERIOD_STORAGE_KEY);
        this.state = proxy({
            data: null,
            loading: false,
            period: this.periods.some((p) => p.key === stored) ? stored : "this_month",
        });
        onWillStart(() => this.load());
    }

    async load() {
        this.state.loading = true;
        try {
            this.state.data = await this.orm.call("mbt.dashboard", "get_data", [this.state.period]);
        } finally {
            this.state.loading = false;
        }
    }

    selectPeriod(key) {
        this.state.period = key;
        browser.localStorage.setItem(PERIOD_STORAGE_KEY, key);
        return this.load();
    }

    // ------------------------------------------------------------------
    // Display
    // ------------------------------------------------------------------

    get greeting() {
        const hour = new Date().getHours();
        if (hour < 12) {
            return _t("Good morning, %s", user.name);
        }
        if (hour < 18) {
            return _t("Good afternoon, %s", user.name);
        }
        return _t("Good evening, %s", user.name);
    }

    get todayLabel() {
        return deserializeDate(this.state.data.today).toFormat("cccc, d LLLL");
    }

    get periodRange() {
        const { date_from, date_to } = this.state.data.period;
        if (date_from === date_to) {
            return formatDate(deserializeDate(date_from));
        }
        return `${formatDate(deserializeDate(date_from))} – ${formatDate(deserializeDate(date_to))}`;
    }

    formatAmount(amount) {
        return formatCurrency(amount || 0, this.state.data.currency_id, { humanReadable: Math.abs(amount) >= 1e6 });
    }

    kpiClass(kpi) {
        return `mbt_kpi mbt_kpi_${kpi.key}`;
    }

    changeLabel(kpi) {
        if (kpi.change === null || kpi.change === undefined) {
            return "";
        }
        const sign = kpi.change > 0 ? "+" : "";
        return _t("%(change)s vs previous period", { change: `${sign}${kpi.change}%` });
    }

    daysLateLabel(invoice) {
        return _t("%s days late", invoice.days_late);
    }

    get revenueMax() {
        const amounts = this.state.data.revenue.buckets.map((b) => b.amount);
        return Math.max(...amounts, 0);
    }

    barStyle(bucket) {
        const max = this.revenueMax;
        const height = max > 0 ? Math.max((bucket.amount / max) * 100, bucket.amount ? 4 : 0) : 0;
        return `height: ${height}%`;
    }

    bucketLabel(bucket) {
        const date = deserializeDate(bucket.date_from);
        switch (this.state.data.revenue.granularity) {
            case "month":
                return date.toFormat("LLL");
            case "day":
                return date.toFormat("ccc d");
            default:
                return date.toFormat("d LLL");
        }
    }

    bucketTitle(bucket) {
        return `${this.bucketLabel(bucket)}: ${this.formatAmount(bucket.amount)}`;
    }

    get topCustomerMax() {
        return Math.max(...this.state.data.top_customers.map((c) => c.amount), 0);
    }

    customerBarStyle(customer) {
        const max = this.topCustomerMax;
        return `width: ${max > 0 ? Math.max((customer.amount / max) * 100, 2) : 0}%`;
    }

    cashBarStyle(key) {
        const cash = this.state.data.cash;
        const max = Math.max(cash.in.amount, cash.out.amount, 0);
        return `width: ${max > 0 ? Math.max((cash[key].amount / max) * 100, 2) : 0}%`;
    }

    // ------------------------------------------------------------------
    // Navigation
    // ------------------------------------------------------------------

    open(action) {
        if (action.client_tag) {
            return this.actionService.doAction(action.client_tag);
        }
        return this.actionService.doAction({
            type: "ir.actions.act_window",
            name: action.name,
            res_model: action.res_model,
            domain: action.domain,
            context: action.context || {},
            views: [
                [false, "list"],
                [false, "form"],
            ],
            target: "current",
        });
    }

    create(quickAction) {
        return this.actionService.doAction({
            type: "ir.actions.act_window",
            name: quickAction.label,
            res_model: quickAction.res_model,
            context: quickAction.context,
            views: [[false, "form"]],
            target: "current",
        });
    }

    openRecord(model, id) {
        return this.actionService.doAction({
            type: "ir.actions.act_window",
            res_model: model,
            res_id: id,
            views: [[false, "form"]],
            target: "current",
        });
    }

    openCustomerInvoices(customer) {
        const { date_from, date_to } = this.state.data.period;
        return this.open({
            name: customer.name,
            res_model: "account.move",
            domain: [
                ["partner_id", "=", customer.partner_id],
                ["move_type", "in", ["out_invoice", "out_refund"]],
                ["state", "=", "posted"],
                ["invoice_date", ">=", date_from],
                ["invoice_date", "<=", date_to],
            ],
        });
    }

    openBucket(bucket) {
        return this.open({
            name: _t("Invoiced"),
            res_model: "account.move",
            domain: [
                ["move_type", "in", ["out_invoice", "out_refund"]],
                ["state", "=", "posted"],
                ["invoice_date", ">=", bucket.date_from],
                ["invoice_date", "<=", bucket.date_to],
            ],
        });
    }
}

registry.category("actions").add("advanced_backend_theme.dashboard", Dashboard);
