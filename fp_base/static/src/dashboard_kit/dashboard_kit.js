import { Component, onWillStart, useState } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { user } from "@web/core/user";
import { useService } from "@web/core/utils/hooks";
import { standardActionServiceProps } from "@web/webclient/actions/action_service";

// Outline icons on a 24 x 24 grid, drawn with the current text colour.
const ICONS = {
    plus: ["M12 5v14", "M5 12h14"],
    orders: [
        "M9 5H7a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V7a2 2 0 0 0-2-2h-2",
        "M9 5a2 2 0 0 1 2-2h2a2 2 0 0 1 0 4h-2a2 2 0 0 1-2-2z",
        "M9 12h.01", "M13 12h2", "M9 16h.01", "M13 16h2",
    ],
    stages: ["M12 4l-8 4l8 4l8-4l-8-4", "M4 12l8 4l8-4", "M4 16l8 4l8-4"],
    checks: ["M9 3h6", "M10 9h4", "M10 3v6L6 20a.7.7 0 0 0 .5 1h11a.7.7 0 0 0 .5-1L14 9V3"],
    hold: [
        "M5 13a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2v6a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2z",
        "M11 16a1 1 0 1 0 2 0a1 1 0 0 0-2 0", "M8 11V7a4 4 0 1 1 8 0v4",
    ],
    deviations: [
        "M12 9v4",
        "M10.363 3.591L2.257 17.125a1.914 1.914 0 0 0 1.636 2.871h16.214a1.914 1.914 0 0 0 1.636-2.87L13.637 3.59a1.914 1.914 0 0 0-3.274 0z",
        "M12 16h.01",
    ],
    draft_readings: [
        "M9.615 20H7a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h8a2 2 0 0 1 2 2v8", "M14 19l2 2l4-4", "M9 8h4", "M9 12h2",
    ],
    overrun: ["M3 12a9 9 0 1 0 18 0a9 9 0 0 0-18 0", "M12 7v5l3 3"],
    late: [
        "M4 7a2 2 0 0 1 2-2h12a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2z", "M16 3v4", "M8 3v4", "M4 11h16",
    ],
    ok: ["M3 12a9 9 0 1 0 18 0a9 9 0 0 0-18 0", "M9 12l2 2l4-4"],
    refresh: ["M20 11A8.1 8.1 0 0 0 4.5 9M4 5v4h4", "M4 13a8.1 8.1 0 0 0 15.5 2m.5 4v-4h-4"],
    plan: [
        "M4 7a2 2 0 0 1 2-2h12a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2z", "M16 3v4", "M8 3v4", "M4 11h16",
        "M9 16l2 2l4-4",
    ],
    products: ["M12 3l8 4.5v9L12 21l-8-4.5v-9L12 3", "M12 12l8-4.5", "M12 12v9", "M12 12L4 7.5"],
    chevron: ["M9 6l6 6l-6 6"],
    yield: ["M7 20h10", "M6 6l6-1l6 1", "M12 3v17", "M9 12L6 6l-3 6a3 3 0 0 0 6 0", "M21 12l-3-6l-3 6a3 3 0 0 0 6 0"],
    waste: ["M4 7h16", "M10 11v6", "M14 11v6", "M5 7l1 12a2 2 0 0 0 2 2h8a2 2 0 0 0 2-2l1-12", "M9 7V4a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v3"],
    downtime: ["M3 12a9 9 0 1 0 18 0a9 9 0 0 0-18 0", "M10 9v6", "M14 9v6"],
    produced: ["M12 3l8 4.5v5", "M12 12l8-4.5", "M12 12v9L4 16.5v-9L12 3", "M12 12L4 7.5", "M15 19l2 2l4-4"],
    machine: ["M4 21V8l5 3V8l5 3V8l6 4v9z", "M9 17h1", "M14 17h1"],
};

export class FpIcon extends Component {
    static template = "fp_base.DashboardIcon";

    static props = {
        name: { type: String },
    };

    get paths() {
        return ICONS[this.props.name] || ICONS.ok;
    }
}

/** Donut with its legend. A part is {key, label, value, tone, action}; tone: muted, green, orange or brown. */
export class FpDonut extends Component {
    static template = "fp_base.DashboardDonut";

    static props = {
        parts: { type: Array },
        // what the parts add up to, under the total in the middle
        unit: { type: String },
        open: { type: Function },
    };

    setup() {
        // key of the part under the pointer or the keyboard focus
        this.state = useState({ hover: false });
    }

    get total() {
        return this.props.parts.reduce((sum, part) => sum + part.value, 0);
    }

    /** Arcs on a circle of length 100, with a small gap between two parts. */
    get arcs() {
        const parts = this.props.parts.filter((part) => part.value);
        const gap = parts.length > 1 ? 1 : 0;
        let start = 0;
        return parts.map((part) => {
            const share = (part.value / this.total) * 100;
            const arc = { part, dash: `${Math.max(share - gap, 0.5)} 100`, offset: -(start + gap / 2) };
            start += share;
            return arc;
        });
    }

    /** What the middle says: the part pointed at, else the total. */
    get center() {
        const part = this.props.parts.find((p) => p.key === this.state.hover);
        return part ? { value: part.value, label: part.label } : { value: this.total, label: this.props.unit };
    }

    get ariaLabel() {
        return this.props.parts.map((part) => `${part.label}: ${part.value}`).join(", ");
    }

    setHover(key) {
        this.state.hover = key;
    }
}

/** Circle gauges in a row. A gauge is {key, label, pct, text, action}; pct null: nothing to measure. */
export class FpGauges extends Component {
    static template = "fp_base.DashboardGauges";

    static props = {
        gauges: { type: Array },
        open: { type: Function },
    };

    pct(value) {
        return value === null || value === undefined ? "–" : `${Math.round(value)}%`;
    }
}

/** Circles inside each other with a figure in the middle, on a dark card.
 * A ring is {key, label, pct, tone}; pct null: nothing to measure. */
export class FpRings extends Component {
    static template = "fp_base.DashboardRings";

    static props = {
        rings: { type: Array },
        value: { type: String },
        label: { type: String },
    };

    get circles() {
        return this.props.rings.map((ring, index) => ({ ...ring, r: 88 - index * 17, pct: Math.min(ring.pct || 0, 100) }));
    }

    get ariaLabel() {
        const rings = this.props.rings.map((ring) => `${ring.label}: ${ring.pct === null ? "–" : `${Math.round(ring.pct)}%`}`);
        return [`${this.props.label}: ${this.props.value}`, ...rings].join(", ");
    }
}

/** Small bars without axis; the last one is highlighted. The figure itself stands next to it. */
export class FpSpark extends Component {
    static template = "fp_base.DashboardSpark";

    static props = {
        values: { type: Array },
    };

    get bars() {
        const top = Math.max(...this.props.values, 0);
        return this.props.values.map((value, index) => ({
            index,
            style: `height: ${top > 0 && value > 0 ? Math.max(14, Math.round((value / top) * 100)) : 6}%`,
        }));
    }
}

/** Columns per day or per part of the period: `value` in front of `compare`, on a scale of whole numbers. */
export class FpColumns extends Component {
    static template = "fp_base.DashboardColumns";

    static props = {
        bars: { type: Array },
        daily: { type: Boolean },
        // legend of the two series
        valueLabel: { type: String },
        compareLabel: { type: String },
        open: { type: Function },
    };

    /** Top of the scale: an even number, so that the middle line is a whole one. */
    get top() {
        const max = Math.max(...this.props.bars.map((bar) => Math.max(bar.value, bar.compare)), 2);
        const step = max <= 10 ? 2 : max <= 20 ? 4 : max <= 50 ? 10 : 10 ** Math.floor(Math.log10(max));
        return Math.ceil(max / step) * step;
    }

    get ticks() {
        return [this.top, this.top / 2, 0];
    }

    height(value) {
        return `height: ${value ? Math.max((value / this.top) * 100, 2) : 0}%`;
    }

    label(bar) {
        return this.props.daily
            ? new Date(`${bar.start}T00:00:00`).toLocaleDateString(undefined, { weekday: "short" })
            : formatDay(bar.start);
    }

    range(bar) {
        return bar.start === bar.end ? formatDay(bar.start) : `${formatDay(bar.start)} – ${formatDay(bar.end)}`;
    }

    ariaLabel(bar) {
        return `${this.range(bar)}: ${this.props.valueLabel} ${bar.value}, ${this.props.compareLabel} ${bar.compare}`;
    }
}

/** Pictures of the first people of a group, and how many more there are. */
export class FpFaces extends Component {
    static template = "fp_base.DashboardFaces";

    static props = {
        faces: { type: Array },
        total: { type: Number },
    };

    get names() {
        return this.props.faces.map((face) => face.name).join(", ");
    }
}

function formatDay(value, withYear = false) {
    const options = { day: "2-digit", month: "short" };
    if (withYear) {
        options.year = "numeric";
    }
    return value ? new Date(`${value}T00:00:00`).toLocaleDateString(undefined, options) : "";
}

/** What the area dashboards share. A dashboard gives `loadData()` and `subtitle`; its data holds user_name,
 * quick and attention. */
export class FpAreaDashboard extends Component {
    static components = { FpIcon, FpDonut, FpGauges, FpRings, FpSpark, FpColumns, FpFaces };

    static props = { ...standardActionServiceProps };

    setup() {
        this.orm = useService("orm");
        this.actionService = useService("action");
        this.state = useState({ data: null, loading: true, ...this.initialFilters });
        this.openAction = (action) => this.open(action);
        onWillStart(() => this.load());
    }

    get initialFilters() {
        return {};
    }

    async load() {
        this.state.loading = true;
        try {
            this.state.data = await this.loadData();
        } finally {
            this.state.loading = false;
        }
    }

    open(action) {
        if (action) {
            return this.actionService.doAction(action);
        }
    }

    // ------------------------------------------------------------------ header
    get todayLabel() {
        return new Date().toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long" });
    }

    get greeting() {
        const hour = new Date().getHours();
        return hour < 12 ? _t("Good morning,") : hour < 18 ? _t("Good afternoon,") : _t("Good evening,");
    }

    get userName() {
        const d = this.state.data;
        return (d && d.user_name) || user.name || "";
    }

    /** Only the items that wait for someone. */
    get todo() {
        return this.state.data.attention.filter((item) => item.value);
    }

    // ------------------------------------------------------------------ formatting
    formatNumber(value, digits = 1) {
        return (value || 0).toLocaleString(undefined, { maximumFractionDigits: digits });
    }

    formatDate(value, withYear = false) {
        return formatDay(value, withYear);
    }

    /** 6.5 -> 06:30 */
    formatHour(value) {
        const minutes = Math.round((value || 0) * 60);
        return `${String(Math.floor(minutes / 60) % 24).padStart(2, "0")}:${String(minutes % 60).padStart(2, "0")}`;
    }

    /** Minutes as "45 min" or "3 h 20 min". */
    formatMinutes(value) {
        const minutes = Math.round(value || 0);
        if (minutes < 60) {
            return _t("%s min", minutes);
        }
        const hours = Math.floor(minutes / 60);
        return minutes % 60 ? _t("%(hours)s h %(minutes)s min", { hours, minutes: minutes % 60 }) : _t("%s h", hours);
    }
}
