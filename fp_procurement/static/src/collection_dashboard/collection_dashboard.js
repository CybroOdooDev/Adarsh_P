import { Component, onWillStart, useRef, useState } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { standardActionServiceProps } from "@web/webclient/actions/action_service";

// Gauge of the "Transit performance" card: arc r=110, centre (150, 150)
const OUTER_ARC = Math.PI * 110;

function gaugeTicks() {
    let d = "";
    for (let i = 0; i <= 40; i++) {
        const angle = Math.PI - (Math.PI * i) / 40;
        const r1 = i % 10 === 0 ? 124 : 128;
        const r2 = 136;
        d += `M${(150 + r1 * Math.cos(angle)).toFixed(1)} ${(150 - r1 * Math.sin(angle)).toFixed(1)}`;
        d += `L${(150 + r2 * Math.cos(angle)).toFixed(1)} ${(150 - r2 * Math.sin(angle)).toFixed(1)}`;
    }
    return d;
}

export class FpCollectionDashboard extends Component {
    static template = "fp_procurement.CollectionDashboard";

    static props = { ...standardActionServiceProps };

    setup() {
        this.orm = useService("orm");
        this.actionService = useService("action");
        this.searchRef = useRef("searchRef");
        this.gaugeTicks = gaugeTicks();
        this.outerArc = OUTER_ARC;
        this.state = useState({
            data: null,
            period: "7",
            centreId: false,
            productId: false,
            dateFrom: "",
            dateTo: "",
            datesOpen: false,
            tab: "all",
            search: "",
            selectedId: false,
            range: "week",
            loading: true,
        });
        onWillStart(() => this.load());
    }

    // ------------------------------------------------------------------ data
    async load() {
        this.state.loading = true;
        const custom = this.state.period === "custom" && this.state.dateFrom && this.state.dateTo;
        const data = await this.orm.call("fp.collection.dashboard", "get_data", [
            custom ? "7" : this.state.period,
            this.state.centreId,
            this.state.productId,
            custom ? this.state.dateFrom : false,
            custom ? this.state.dateTo : false,
        ]);
        this.state.data = data;
        this.state.dateFrom = data.date_from;
        this.state.dateTo = data.date_to;
        if (!data.loads.some((load) => load.id === this.state.selectedId)) {
            this.state.selectedId = data.loads.length ? data.loads[0].id : false;
        }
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
    }

    async setCentre(value) {
        this.state.centreId = value ? parseInt(value) : false;
        await this.load();
    }

    async setProduct(value) {
        this.state.productId = value ? parseInt(value) : false;
        await this.load();
    }

    async resetFilters() {
        Object.assign(this.state, {
            centreId: false,
            productId: false,
            period: "7",
            search: "",
            tab: "all",
            datesOpen: false,
        });
        await this.load();
    }

    get activeFilterCount() {
        const s = this.state;
        return [s.centreId, s.productId, s.period !== "7", s.search, s.tab !== "all"].filter(Boolean).length;
    }

    focusSearch() {
        const input = this.searchRef.el;
        if (input) {
            input.focus();
            input.select();
        }
    }

    get subtitle() {
        const d = this.state.data;
        if (!d) {
            return "";
        }
        const count = d.load_counts.received;
        const loads = count === 1 ? _t("1 load received") : _t("%s loads received", count);
        return `${loads} · ${d.range_label}`;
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

    // ------------------------------------------------------------------ loads
    get filteredLoads() {
        const loads = this.state.data ? this.state.data.loads : [];
        const search = this.state.search.trim().toLowerCase();
        return loads.filter(
            (load) =>
                (this.state.tab === "all" || load.state === this.state.tab) &&
                (!search ||
                    `${load.name} ${load.from} ${load.to} ${load.vehicle} ${load.product}`
                        .toLowerCase()
                        .includes(search))
        );
    }

    get selectedLoad() {
        const loads = this.filteredLoads;
        return loads.find((load) => load.id === this.state.selectedId) || loads[0] || null;
    }

    get tabs() {
        const counts = this.state.data ? this.state.data.load_counts : { draft: 0, dispatched: 0, received: 0 };
        return [
            { key: "all", label: _t("All loads"), count: counts.draft + counts.dispatched + counts.received },
            { key: "draft", label: _t("Draft"), count: counts.draft },
            { key: "dispatched", label: _t("In transit"), count: counts.dispatched },
            { key: "received", label: _t("Received"), count: counts.received },
        ];
    }

    setSearch(value) {
        this.state.search = value;
    }

    setTab(tab) {
        this.state.tab = tab;
    }

    selectLoad(load) {
        this.state.selectedId = load.id;
    }

    stepClass(step, load) {
        if (!step.done) {
            return "o_fcd_dot_todo";
        }
        const lastDone = [...load.steps].reverse().find((s) => s.done);
        return lastDone && lastDone.key === step.key ? "o_fcd_dot_current" : "o_fcd_dot_done";
    }

    stepValue(step, load) {
        if (step.qty !== undefined && step.qty !== null) {
            return this.formatQty(step.qty, load.unit);
        }
        return step.value || "—";
    }

    statusTitle(load) {
        if (load.stage === 3) {
            return _t("%s%% received", load.received_pct);
        }
        if (load.stage === 2) {
            return _t("In transit");
        }
        return _t("Not dispatched");
    }

    statusSub(load) {
        const days = this.formatNumber(load.days, 1);
        if (load.stage === 3) {
            return _t("%(centre)s · reached in %(days)s days", { centre: load.from_name, days });
        }
        if (load.stage === 2) {
            return _t("%(centre)s · %(days)s days on the road", { centre: load.from_name, days });
        }
        return _t("%s · loading at the centre", load.from_name);
    }

    actionLabel(load) {
        if (load.state === "dispatched") {
            return _t("Receive load");
        }
        if (load.state === "draft") {
            return _t("Dispatch load");
        }
        return _t("View load");
    }

    ringDash(load) {
        const length = 2 * Math.PI * 10;
        return `${((load.progress || 0) / 100) * length} ${length}`;
    }

    openLoad(load) {
        return this.actionService.doAction({
            type: "ir.actions.act_window",
            res_model: "stock.picking",
            res_id: load.open_id || load.id,
            views: [[false, "form"]],
            target: "current",
        });
    }

    async printLoad(load) {
        if (!load.report_id) {
            return;
        }
        const action = await this.orm.call("ir.actions.report", "report_action", [[load.report_id], [load.id]]);
        return this.actionService.doAction(action);
    }

    newShiftSheet() {
        return this.actionService.doAction({
            type: "ir.actions.act_window",
            res_model: "fp.collection.shift.sheet",
            views: [[false, "form"]],
            target: "current",
        });
    }

    // ------------------------------------------------------------------ top farmers
    rankWidth(farmer, lead) {
        return `width: ${lead.qty ? Math.max(4, Math.round((farmer.qty / lead.qty) * 100)) : 0}%`;
    }

    participationDash(tf) {
        const length = 2 * Math.PI * 18;
        return `${((tf.delivered_pct || 0) / 100) * length} ${length}`;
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

    // ------------------------------------------------------------------ KPI cards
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

    ratePoints(points) {
        // dotted rate line of the "Average rate" card: 110 x 56 viewBox, values between y=12 and y=46
        const values = points.map((p) => p.value).filter((v) => v !== null && v !== undefined);
        const min = Math.min(...values);
        const max = Math.max(...values);
        const span = max - min || 1;
        const step = points.length > 1 ? 100 / (points.length - 1) : 0;
        const last = [...points].reverse().find((p) => p.value !== null && p.value !== undefined);
        return points.map((p, index) => {
            const has = p.value !== null && p.value !== undefined;
            return {
                x: 5 + index * step,
                y: has ? (values.length > 1 ? 46 - ((p.value - min) / span) * 34 : 12) : 46,
                has,
                last: has && p === last,
                label: p.label,
                value: p.value,
            };
        });
    }

    ratePath(points) {
        const coords = this.ratePoints(points).filter((p) => p.has);
        return coords.length > 1
            ? coords.map((c, index) => `${index ? "L" : "M"}${c.x.toFixed(1)} ${c.y.toFixed(1)}`).join(" ")
            : "";
    }

    payoutBadge(payout) {
        if (payout.kind !== "payout") {
            return null;
        }
        return payout.value
            ? { text: _t("%s pending", payout.count), cls: "o_fcd_badge_warn" }
            : { text: _t("All settled"), cls: "o_fcd_badge_ok" };
    }

    payoutSub(payout) {
        if (payout.kind === "payout") {
            if (payout.count) {
                return payout.count === 1 ? _t("1 bill pending") : _t("%s bills pending", payout.count);
            }
            return _t("All bills paid · %s paid in this period", this.formatMoney(payout.paid));
        }
        return payout.parts.map((part) => `${part.name} ${this.formatNumber(part.amount, 1)}`).join(" · ");
    }

    formatPayout(payout) {
        return payout.kind === "payout" ? this.formatMoney(payout.value) : this.formatQty(payout.value, payout.unit);
    }

    formatPart(payout, part) {
        return payout.kind === "payout" ? this.formatMoney(part.amount) : this.formatNumber(part.amount, 1);
    }

    partSub(part) {
        const paid = part.count === 1 ? _t("1 payment") : _t("%s payments", part.count);
        return part.due ? _t("%(paid)s · %(due)s due", { paid, due: this.formatMoney(part.due) }) : paid;
    }

    draftNote(po) {
        return po.draft_count === 1
            ? _t("1 draft bill not posted yet: post it to pay it")
            : _t("%s draft bills not posted yet: post them to pay them", po.draft_count);
    }

    paymentsTitle(payout) {
        return payout.kind === "payout" ? _t("Farmer payments") : payout.title;
    }

    paymentsSub(d) {
        if (d.hero.payout.kind === "payout") {
            const po = d.hero.payout;
            return _t("%(bought)s bought · %(paid)s paid in this period · %(due)s still due", {
                bought: this.formatMoney(po.purchased),
                paid: this.formatMoney(po.paid),
                due: this.formatMoney(po.value),
            });
        }
        return _t("%(qty)s collected in this period", {
            qty: this.formatQty(d.hero.collected.value, d.hero.collected.unit),
        });
    }

    // ------------------------------------------------------------------ transit performance
    get transit() {
        return this.state.data ? this.state.data.transit[this.state.range] : null;
    }

    get rangeTabs() {
        const transit = this.state.data ? this.state.data.transit : {};
        return ["week", "month", "all"].map((key) => ({ key, label: transit[key] ? transit[key].label : key }));
    }

    setRange(key) {
        this.state.range = key;
    }

    transitBars(t, unit) {
        const share = (part, total) => (total ? Math.round((part / total) * 100) : 0);
        return [
            {
                key: "volume",
                label: _t("Volume received"),
                value: `${this.formatNumber(t.received, 1)} / ${this.formatQty(t.dispatched, unit)}`,
                pct: t.received_pct,
                cls: "o_fcd_q_teal",
                action: t.actions.received,
            },
            {
                key: "shrinkage",
                label: _t("Shrinkage"),
                value: `${this.formatQty(t.shrinkage_qty, unit)} · ${this.formatNumber(t.shrinkage_pct, 2)}%`,
                pct: Math.min(100, Math.max(0, t.shrinkage_pct * 10)),
                cls: "o_fcd_q_orange",
                action: t.actions.received,
            },
            {
                key: "loads",
                label: _t("Within tolerance"),
                value: `${t.loads - t.over} / ${t.loads}`,
                pct: share(t.loads - t.over, t.loads),
                cls: "o_fcd_q_accent",
                action: t.actions.received,
            },
            {
                key: "over",
                label: _t("Over tolerance"),
                value: `${t.over} / ${t.loads}`,
                pct: share(t.over, t.loads),
                cls: "o_fcd_q_dark",
                action: t.actions.over,
            },
        ];
    }

    barFill(bar) {
        return `width: ${Math.max(bar.pct, 44)}%`;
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
            ? new Date(`${value}T00:00:00`).toLocaleDateString(undefined, { day: "2-digit", month: "short", year: "numeric" })
            : "";
    }

    formatMoney(value, symbol = true) {
        const currency = this.state.data ? this.state.data.currency : { symbol: "", position: "after" };
        const text = this.formatNumber(value, 2, true);
        if (!symbol) {
            return this.formatNumber(value, 2);
        }
        return currency.position === "before" ? `${currency.symbol}${text}` : `${text} ${currency.symbol}`;
    }

    formatQty(value, unit, digits = 1) {
        return unit ? `${this.formatNumber(value, digits)} ${unit}` : this.formatNumber(value, digits);
    }

    open(action) {
        if (action) {
            return this.actionService.doAction(action);
        }
    }
}

registry.category("actions").add("fp_procurement.collection_dashboard", FpCollectionDashboard);
