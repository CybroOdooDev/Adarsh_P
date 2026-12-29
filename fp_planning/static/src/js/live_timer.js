/** @odoo-module **/

import { Component, onMounted, onWillUnmount, onWillUpdateProps, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { standardFieldProps } from "@web/views/fields/standard_field_props";

const { DateTime } = luxon;

function formatSeconds(totalSeconds) {
    const secs = Math.max(0, Math.floor(totalSeconds));
    const h = Math.floor(secs / 3600);
    const m = Math.floor((secs % 3600) / 60);
    const s = secs % 60;
    const pad = (n) => String(n).padStart(2, "0");
    return `${pad(h)}:${pad(m)}:${pad(s)}`;
}

export class FpLiveTimerField extends Component {
    static template = "fp_planning.LiveTimerField";
    static props = { ...standardFieldProps };

    setup() {
        this.state = useState({ display: "00:00:00", running: false });
        this._interval = null;

        onMounted(() => this._syncTimer(this.props));
        onWillUpdateProps((nextProps) => this._syncTimer(nextProps));
        onWillUnmount(() => this._stopInterval());
    }

    _syncTimer(props) {
        this._stopInterval();
        this._computeDisplay(props);
        if (props.record.data.timer_start) {
            this._interval = setInterval(() => {
                this._computeDisplay(this.props);
            }, 1000);
        }
    }

    _stopInterval() {
        if (this._interval) {
            clearInterval(this._interval);
            this._interval = null;
        }
    }

    _computeDisplay(props = this.props) {
        const baseHours = props.record.data[props.name] || 0;
        const timerStart = props.record.data.timer_start;
        let totalSeconds = Math.round(baseHours * 3600);
        if (timerStart) {
            const elapsed = DateTime.now().toSeconds() - timerStart.toSeconds();
            if (elapsed > 0) {
                totalSeconds += elapsed;
            }
        }
        this.state.running = Boolean(timerStart);
        this.state.display = formatSeconds(totalSeconds);
    }
}

registry.category("fields").add("fp_live_timer", {
    component: FpLiveTimerField,
    supportedTypes: ["float"],
});
