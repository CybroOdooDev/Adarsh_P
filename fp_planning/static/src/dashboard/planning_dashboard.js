import { FpAreaDashboard } from "@fp_base/dashboard_kit/dashboard_kit";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";

const ADD_SHIFTS = "fp_planning.fp_add_shift_wizard_action";

export class FpWorkforceDashboard extends FpAreaDashboard {
    static template = "fp_planning.Dashboard";

    get initialFilters() {
        return { period: "today", shiftId: false };
    }

    // ------------------------------------------------------------------ data
    async loadData() {
        const data = await this.orm.call("fp.workforce.dashboard", "get_data", [this.state.period, this.state.shiftId]);
        if (!data.no_access) {
            this.state.shiftId = data.shift_id;
        }
        return data;
    }

    async setPeriod(period) {
        this.state.period = period;
        await this.load();
    }

    async setShift(value) {
        this.state.shiftId = value ? parseInt(value) : false;
        await this.load();
    }

    open(action) {
        return action === ADD_SHIFTS ? this.addShifts() : super.open(action);
    }

    addShifts() {
        const { start, end } = this.state.data;
        return this.actionService.doAction(ADD_SHIFTS, {
            additionalContext: { default_date_from: start, default_date_to: end },
            onClose: () => this.load(),
        });
    }

    // ------------------------------------------------------------------ texts
    get periodLabel() {
        const d = this.state.data;
        return d.periods.find((period) => period.key === d.period).label;
    }

    get subtitle() {
        const { workers } = this.state.data;
        const period = this.periodLabel;
        if (!workers) {
            return _t("%s: nobody planned yet", period);
        }
        return workers === 1 ? _t("%s: 1 worker planned", period) : _t("%(period)s: %(count)s workers planned", { period, count: workers });
    }

    get rangeLabel() {
        const { start, end } = this.state.data;
        return start === end ? this.formatDate(start, true) : `${this.formatDate(start)} – ${this.formatDate(end, true)}`;
    }

    get shiftUnit() {
        const total = this.state.data.parts.reduce((sum, part) => sum + part.value, 0);
        return total === 1 ? _t("shift") : _t("shifts");
    }

    get gauges() {
        return this.state.data.gauges.map((gauge) => ({ ...gauge, text: this.gaugeText(gauge) }));
    }

    gaugeText({ key, unit, done, total }) {
        if (!total) {
            return key === "certified" ? _t("No certificate needed") : unit === "crews" ? _t("No crew yet") : _t("No shift yet");
        }
        return unit === "crews" ? _t("%(done)s of %(total)s crews", { done, total }) : _t("%(done)s of %(total)s shifts", { done, total });
    }

    // ------------------------------------------------------------------ the shift that runs now
    get nowRings() {
        const { now } = this.state.data;
        return [
            { key: "time", label: _t("Shift done"), pct: now.pct, tone: "a" },
            { key: "on_line", label: _t("On a line"), pct: now.workers ? (now.on_line / now.workers) * 100 : null, tone: "b" },
        ];
    }

    get nowWorkers() {
        const { workers } = this.state.data.now;
        return workers === 1 ? _t("worker") : _t("workers");
    }

    hours(shift) {
        return `${this.formatHour(shift.start)} – ${this.formatHour(shift.end)}`;
    }

    // ------------------------------------------------------------------ the week
    weekday(day) {
        return new Date(`${day.date}T00:00:00`).toLocaleDateString(undefined, { weekday: "short" });
    }

    cellStyle(cell) {
        const { max } = this.state.data.coverage;
        return cell.value ? `--fpp-heat: ${Math.round(18 + (cell.value / max) * 82)}%` : "";
    }

    cellTitle(row, cell) {
        const planned = _t("%(shift)s, %(date)s: %(count)s planned", { shift: row.name, date: this.formatDate(cell.date), count: cell.value });
        return cell.draft ? _t("%(planned)s, %(draft)s not published", { planned, draft: cell.draft }) : planned;
    }

    stateClass(state) {
        return { draft: "o_fpp_wa", confirmed: "o_fpp_ok", done: "o_fpp_in" }[state];
    }
}

registry.category("actions").add("fp_planning.dashboard", FpWorkforceDashboard);
