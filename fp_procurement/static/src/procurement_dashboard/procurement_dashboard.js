import { Component, onWillStart, useExternalListener, useState } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { standardActionServiceProps } from "@web/webclient/actions/action_service";

export class FpProcurementDashboard extends Component {
    static template = "fp_procurement.ProcurementDashboard";

    static props = { ...standardActionServiceProps };

    setup() {
        this.orm = useService("orm");
        this.actionService = useService("action");
        this.state = useState({
            data: null,
            period: "30",
            partnerId: false,
            plantId: false,
            dateFrom: "",
            dateTo: "",
            datesOpen: false,
            menu: false,
            menuSearch: "",
            tab: "confirmed",
            search: "",
            loading: true,
        });
        onWillStart(() => this.load());
        useExternalListener(window, "click", () => {
            this.state.menu = false;
        });
    }

    // ------------------------------------------------------------------ data
    async load() {
        this.state.loading = true;
        const custom = this.state.period === "custom" && this.state.dateFrom && this.state.dateTo;
        const data = await this.orm.call("fp.procurement.dashboard", "get_data", [
            custom ? "30" : this.state.period,
            this.state.partnerId,
            this.state.plantId,
            custom ? this.state.dateFrom : false,
            custom ? this.state.dateTo : false,
        ]);
        this.state.data = data;
        this.state.dateFrom = data.date_from;
        this.state.dateTo = data.date_to;
        this.state.loading = false;
    }

    async setPeriod(period) {
        this.state.period = period;
        this.state.datesOpen = period === "custom";
        if (period !== "custom") {
            await this.load();
        }
    }

    async setDate(which, value) {
        this.state[which] = value;
        this.state.period = "custom";
        if (this.state.dateFrom && this.state.dateTo) {
            await this.load();
        }
    }

    toggleDates() {
        this.state.datesOpen = !this.state.datesOpen;
        this.state.menu = false;
    }

    // ------------------------------------------------------- filter menus
    toggleMenu(key) {
        this.state.menu = this.state.menu === key ? false : key;
        this.state.menuSearch = "";
        this.state.datesOpen = false;
    }

    menuItems(key) {
        const d = this.state.data;
        if (key === "period") {
            return [
                ...d.periods.map((p) => ({ key: p.key, value: p.key, label: p.label, on: p.key === this.state.period })),
                { key: "custom", value: "custom", label: _t("Custom dates"), on: this.state.period === "custom" },
            ];
        }
        const current = key === "partner" ? this.state.partnerId : this.state.plantId;
        const list = key === "partner" ? d.suppliers : d.plants;
        const search = this.state.menuSearch.trim().toLowerCase();
        return [
            { key: "all", value: "", label: key === "partner" ? _t("All suppliers") : _t("All plants"), on: !current },
            ...list.map((r) => ({ key: r.id, value: r.id, label: r.name, on: r.id === current })),
        ].filter((it) => !search || it.label.toLowerCase().includes(search));
    }

    menuLabel(key) {
        const on = this.menuItems(key).find((it) => it.on);
        return on ? on.label : "";
    }

    async pickMenu(key, value) {
        this.state.menu = false;
        if (key === "period") {
            await this.setPeriod(value);
        } else if (key === "partner") {
            await this.setPartner(value);
        } else {
            await this.setPlant(value);
        }
    }

    async setPartner(value) {
        this.state.partnerId = value ? parseInt(value) : false;
        await this.load();
    }

    async setPlant(value) {
        this.state.plantId = value ? parseInt(value) : false;
        await this.load();
    }

    async resetFilters() {
        Object.assign(this.state, { partnerId: false, plantId: false, period: "30", search: "", datesOpen: false });
        await this.load();
    }

    get activeFilterCount() {
        const s = this.state;
        return [s.partnerId, s.plantId, s.period !== "30", s.search].filter(Boolean).length;
    }

    get subtitle() {
        const d = this.state.data;
        if (!d) {
            return "";
        }
        const parts = [];
        if (d.purchase.hero) {
            const count = d.purchase.hero.ordered.count;
            parts.push(count === 1 ? _t("1 purchase order confirmed") : _t("%s purchase orders confirmed", count));
        }
        if (d.gate) {
            parts.push(d.gate.arrived === 1 ? _t("1 vehicle at the gate") : _t("%s vehicles at the gate", d.gate.arrived));
        }
        parts.push(d.range_label);
        return parts.join(" · ");
    }

    get dateChip() {
        const d = this.state.data;
        if (!d) {
            return "";
        }
        const fmt = (value) =>
            new Date(`${value}T00:00:00`).toLocaleDateString(undefined, { day: "2-digit", month: "short" });
        return `${fmt(d.date_from)} – ${fmt(d.date_to)}`;
    }

    // ------------------------------------------------------------------ purchase orders
    get tabs() {
        const counts = this.state.data ? this.state.data.purchase.counts : {};
        return [
            { key: "rfq", label: _t("RFQs"), count: counts.rfq || 0 },
            { key: "approve", label: _t("To approve"), count: counts.approve || 0 },
            { key: "confirmed", label: _t("Confirmed"), count: counts.confirmed || 0 },
            { key: "late", label: _t("Late"), count: counts.late || 0 },
        ];
    }

    setTab(tab) {
        this.state.tab = tab;
    }

    setSearch(value) {
        this.state.search = value;
    }

    get filteredOrders() {
        const orders = this.state.data ? this.state.data.purchase.orders : [];
        const search = this.state.search.trim().toLowerCase();
        return orders.filter(
            (o) => o.tab === this.state.tab && (!search || `${o.name} ${o.partner}`.toLowerCase().includes(search))
        );
    }

    openOrder(order) {
        return this.actionService.doAction({
            type: "ir.actions.act_window",
            res_model: "purchase.order",
            res_id: order.id,
            views: [[false, "form"]],
            target: "current",
        });
    }

    newRfq() {
        return this.actionService.doAction({
            type: "ir.actions.act_window",
            res_model: "purchase.order",
            views: [[false, "form"]],
            target: "current",
        });
    }

    // ------------------------------------------------------------------ KPI helpers
    trendText(trend) {
        if (trend === null || trend === undefined) {
            return _t("No data for previous period");
        }
        const sign = trend > 0 ? "+" : "";
        return _t("%s%% vs previous period", `${sign}${this.formatNumber(trend, 1)}`);
    }

    trendClass(trend) {
        if (trend === null || trend === undefined || trend === 0) {
            return "";
        }
        return trend > 0 ? "o_fcd_up" : "o_fcd_down";
    }

    barLabel(bar) {
        return (bar.label || "").split(" ")[0];
    }

    barStyle(bar, bars, key, min, max) {
        const top = Math.max(...bars.map((b) => b[key] || 0), 0);
        const height = top ? Math.max(min, Math.round(((bar[key] || 0) / top) * max)) : min;
        return `height: ${height}px`;
    }

    isTop(bar, bars, key) {
        const top = Math.max(...bars.map((b) => b[key] || 0), 0);
        return top > 0 && bar[key] === top;
    }

    get deliveryRings() {
        return [
            { key: "ontime", r: 118, width: 20, color: "#C25A10", track: "#FFE6D0", cls: "o_fcd_q_accent",
              label: _t("On time"), title: _t("Delivered on time"), unit: _t("receipts"), action: "received_action" },
            { key: "received", r: 92, width: 13, color: "#3F1D15", track: "#EADCCD", cls: "o_fcd_q_dark",
              label: _t("Received"), title: _t("Received"), unit: _t("receipts"), action: "received_action" },
            { key: "late", r: 68, width: 13, color: "#992B1E", track: "#F3DDD5", cls: "o_fcd_q_orange",
              label: _t("Late"), title: _t("Late"), unit: _t("open"), action: "late_action" },
        ];
    }

    /** [done, total] behind each ring */
    deliveryPart(rc, key) {
        if (key === "ontime") {
            return [rc.on_time_ok || 0, rc.on_time_total || 0];
        }
        if (key === "received") {
            return [rc.received || 0, (rc.received || 0) + (rc.open || 0)];
        }
        return [rc.late || 0, rc.open || 0];
    }

    deliveryPct(rc, key) {
        const [done, total] = this.deliveryPart(rc, key);
        return total ? Math.round((done / total) * 100) : 0;
    }

    // half-circle rings centred on (150, 150)
    ringPath(r) {
        return `M${150 - r} 150A${r} ${r} 0 0 1 ${150 + r} 150`;
    }

    ringDash(r, pct) {
        return `${((Math.min(pct, 100) / 100) * Math.PI * r).toFixed(1)} 999`;
    }

    get gaugeTicks() {
        const ticks = [];
        for (let i = 0; i <= 40; i++) {
            const a = Math.PI - (i / 40) * Math.PI;
            const major = i % 10 === 0;
            const r1 = 136;
            const r2 = major ? 146 : 142;
            ticks.push({
                major,
                x1: (150 + r1 * Math.cos(a)).toFixed(1), y1: (150 - r1 * Math.sin(a)).toFixed(1),
                x2: (150 + r2 * Math.cos(a)).toFixed(1), y2: (150 - r2 * Math.sin(a)).toFixed(1),
            });
        }
        return ticks;
    }

    get gaugeLabels() {
        return [0, 25, 50, 75, 100].map((v) => {
            const a = Math.PI - (v / 100) * Math.PI;
            const r = 158;
            return { text: String(v), x: (150 + r * Math.cos(a)).toFixed(1), y: (154 - r * Math.sin(a)).toFixed(1) };
        });
    }

    // "Ordered vs received" chart: plot from y=10 to y=168, x from 66 to 1096
    flowBars(ch) {
        const top = ch.max || 1;
        const step = 1030 / Math.max(ch.bars.length, 1);
        return ch.bars.map((b, i) => {
            const oh = b.ordered ? Math.max(3, (b.ordered / top) * 158) : 0;
            const rh = b.received ? Math.max(3, (b.received / top) * 158) : 0;
            return { ...b, x: 66 + i * step + (step - 64) / 2, oy: 168 - oh, oh, ry: 168 - rh, rh };
        });
    }

    flowGrid(ch) {
        const top = ch.max || 0;
        return [0, 0.5, 1].map((f) => ({ y: 168 - f * 158, label: this.formatShort(top * f) }));
    }

    formatShort(value) {
        const v = Math.abs(value || 0);
        if (v >= 1e6) {
            return `${this.formatNumber(value / 1e6, 1)}M`;
        }
        if (v >= 1e3) {
            return `${this.formatNumber(value / 1e3, 0)}K`;
        }
        return this.formatNumber(value, 0);
    }

    waitText(minutes) {
        if (minutes < 60) {
            return _t("%s min inside", minutes);
        }
        return _t("%s h inside", this.formatNumber(minutes / 60, 1));
    }

    // ------------------------------------------------------------------ top suppliers
    rankWidth(supplier, lead) {
        return `width: ${lead.amount ? Math.max(4, Math.round((supplier.amount / lead.amount) * 100)) : 0}%`;
    }

    initials(text) {
        return (text || "?")
            .replace(/[^A-Za-z0-9 ]/g, " ")
            .split(" ")
            .filter(Boolean)
            .slice(0, 2)
            .map((word) => word[0].toUpperCase())
            .join("");
    }

    // ------------------------------------------------------------------ formatting
    formatNumber(value, digits = 1, fixed = false) {
        return (value || 0).toLocaleString(undefined, {
            minimumFractionDigits: fixed ? digits : 0,
            maximumFractionDigits: digits,
        });
    }

    formatDate(value) {
        return value
            ? new Date(`${value}T00:00:00`).toLocaleDateString(undefined, { day: "2-digit", month: "short" })
            : "";
    }

    formatMoney(value) {
        const currency = this.state.data ? this.state.data.currency : { symbol: "", position: "after" };
        const text = this.formatNumber(value, 2, true);
        return currency.position === "before" ? `${currency.symbol}${text}` : `${text} ${currency.symbol}`;
    }

    formatKg(value) {
        return `${this.formatNumber(value, 1)} kg`;
    }

    open(action) {
        if (action) {
            return this.actionService.doAction(action);
        }
    }
}

registry.category("actions").add("fp_procurement.procurement_dashboard", FpProcurementDashboard);
