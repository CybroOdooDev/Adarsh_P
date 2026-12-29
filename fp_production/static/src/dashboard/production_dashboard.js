import { FpAreaDashboard } from "@fp_base/dashboard_kit/dashboard_kit";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";

const TONES = { draft: "muted", confirmed: "green", in_progress: "orange", qc: "brown" };

export class FpProductionDashboard extends FpAreaDashboard {
    static template = "fp_production.Dashboard";

    get initialFilters() {
        return { period: "7", plantId: false, lineId: false };
    }

    // ------------------------------------------------------------------ data
    async loadData() {
        const { period, plantId, lineId } = this.state;
        const data = await this.orm.call("fp.production.dashboard", "get_data", [period, plantId, lineId]);
        if (!data.no_access) {
            this.state.plantId = data.plant_id;
            this.state.lineId = data.line_id;
        }
        return data;
    }

    async setPeriod(period) {
        this.state.period = period;
        await this.load();
    }

    async setPlant(value) {
        this.state.plantId = value ? parseInt(value) : false;
        this.state.lineId = false;
        await this.load();
    }

    async setLine(value) {
        this.state.lineId = value ? parseInt(value) : false;
        await this.load();
    }

    // ------------------------------------------------------------------ header
    nowValue(key) {
        const card = this.state.data.now.find((c) => c.key === key);
        return card ? card.value : 0;
    }

    get subtitle() {
        const running = this.nowValue("in_progress");
        const ready = this.nowValue("confirmed");
        const held = this.nowValue("hold");
        const parts = [
            running === 1 ? _t("1 order in progress") : _t("%s orders in progress", running),
            ready === 1 ? _t("1 ready to start") : _t("%s ready to start", ready),
        ];
        if (held) {
            parts.push(held === 1 ? _t("1 batch on hold") : _t("%s batches on hold", held));
        }
        return parts.join(" · ");
    }

    get rangeLabel() {
        const d = this.state.data;
        const from = this.formatDate(d.date_from, true);
        const to = this.formatDate(d.date_to, true);
        return from === to ? from : `${from} – ${to}`;
    }

    get periodLabel() {
        const d = this.state.data;
        const period = d.periods.find((p) => p.key === d.period);
        return period ? period.label : "";
    }

    // ------------------------------------------------------------------ donut: the open orders by status
    get orderParts() {
        return this.state.data.now
            .filter((card) => card.key !== "hold")
            .map((card) => ({ ...card, tone: TONES[card.key] }));
    }

    get orderUnit() {
        const total = this.orderParts.reduce((sum, part) => sum + part.value, 0);
        return total === 1 ? _t("open order") : _t("open orders");
    }

    get heldCard() {
        return this.state.data.now.find((card) => card.key === "hold" && card.value);
    }

    // ------------------------------------------------------------------ circle gauges
    get gauges() {
        const { stages, readings, qc } = this.state.data.kpis;
        const gauges = [
            {
                key: "stages",
                label: _t("Stages on time"),
                pct: stages.on_time_pct,
                text: stages.timed ? _t("%(done)s of %(total)s stages", { done: stages.on_time, total: stages.timed }) : _t("No stage completed"),
                action: stages.action,
            },
            {
                key: "readings",
                label: _t("Readings in limits"),
                pct: readings.in_limit_pct,
                text: readings.value
                    ? _t("%(done)s of %(total)s readings", { done: readings.value - readings.deviations, total: readings.value })
                    : _t("No reading confirmed"),
                action: readings.action,
            },
        ];
        if (qc) {
            gauges.push({
                key: "qc",
                label: _t("QC passed"),
                pct: qc.pass_pct,
                text: qc.total ? _t("%(done)s of %(total)s checks", { done: qc.passed, total: qc.total }) : _t("No check validated"),
                action: qc.action,
            });
        }
        return gauges;
    }

    // ------------------------------------------------------------------ OEE
    get oeeRings() {
        const { availability, performance, quality } = this.state.data.kpis.oee;
        return [
            { key: "availability", label: _t("Availability"), pct: availability, tone: "a" },
            { key: "performance", label: _t("Performance"), pct: performance, tone: "b" },
            { key: "quality", label: _t("Quality"), pct: quality, tone: "c" },
        ];
    }

    pct(value) {
        return value === null ? "–" : `${this.formatNumber(value, 0)}%`;
    }

    // ------------------------------------------------------------------ figures of the period
    get tiles() {
        const { kpis, chart } = this.state.data;
        const { produced, waste, downtime } = kpis;
        const tiles = [
            {
                key: "produced", label: _t("Orders produced"), value: this.formatNumber(produced.value, 0),
                text: produced.qty ? `${this.formatNumber(produced.qty, 1)} ${produced.uom}` : "",
                trend: produced.trend, spark: chart.bars.map((bar) => bar.value), action: produced.action,
            },
            {
                key: "yield", label: _t("Stage yield"),
                value: kpis.yield.value === null ? "–" : `${this.formatNumber(kpis.yield.value, 1)}%`,
                text: kpis.yield.count === 1 ? _t("1 stage measured") : _t("%s stages measured", kpis.yield.count),
                spark: kpis.yield.spark, action: kpis.yield.action,
            },
            {
                key: "downtime", label: _t("Downtime"), value: this.formatMinutes(downtime.minutes),
                text: downtime.stops === 1 ? _t("1 stop") : _t("%s stops", downtime.stops),
                spark: downtime.spark, action: downtime.action,
            },
        ];
        if (waste) {
            tiles.splice(2, 0, {
                key: "waste", label: _t("Waste cost"), value: this.formatMoney(waste.cost),
                text: waste.count === 1 ? _t("1 record") : _t("%s records", waste.count),
                spark: waste.spark, action: waste.action,
            });
        }
        return tiles;
    }

    formatMoney(value) {
        const { symbol, position } = this.state.data.currency;
        const text = this.formatNumber(value, Math.abs(value) < 1000 ? 2 : 0);
        return position === "before" ? `${symbol}${text}` : `${text} ${symbol}`;
    }

    // ------------------------------------------------------------------ work centers
    get floorText() {
        const lines = this.state.data.lines_running;
        return lines ? _t("%(busy)s of %(total)s production lines running", { busy: lines.busy, total: lines.total }) : "";
    }

    floorTime(tile) {
        const spent = this.formatMinutes(tile.minutes);
        return tile.expected ? _t("%(spent)s of %(expected)s", { spent, expected: this.formatMinutes(tile.expected) }) : spent;
    }

    // ------------------------------------------------------------------ trend
    trendText(trend) {
        const sign = trend > 0 ? "+" : "";
        return _t("%s%% vs previous period", `${sign}${this.formatNumber(trend, 0)}`);
    }

    trendClass(trend) {
        return trend > 0 ? "o_fpp_ok" : trend < 0 ? "o_fpp_er" : "o_fpp_ne";
    }

    // ------------------------------------------------------------------ lists
    rankWidth(product) {
        const lead = this.state.data.top[0];
        return `width: ${lead && lead.qty ? Math.max(4, Math.round((product.qty / lead.qty) * 100)) : 0}%`;
    }

    statusClass(status) {
        return { hold: "o_fpp_ho", qc: "o_fpp_wa", progress: "o_fpp_in" }[status] || "o_fpp_ne";
    }

    openOrder(row) {
        return this.actionService.doAction({
            type: "ir.actions.act_window",
            res_model: "mrp.production",
            res_id: row.id,
            views: [[false, "form"]],
            target: "current",
        });
    }
}

registry.category("actions").add("fp_production.dashboard", FpProductionDashboard);
