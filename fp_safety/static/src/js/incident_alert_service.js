/** Part of Food Processing ERP Suite. See LICENSE file for full copyright and licensing details. */
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";

/**
 * Shows a sticky warning in the top right corner, with a beep, when another user reports a
 * food safety incident. Sent by fp.incident._fp_broadcast through the bus.
 */
function beep(critical) {
    try {
        const AudioCtx = window.AudioContext || window.webkitAudioContext;
        if (!AudioCtx) {
            return;
        }
        const ctx = new AudioCtx();
        const count = critical ? 3 : 2;
        for (let i = 0; i < count; i++) {
            const start = ctx.currentTime + i * 0.35;
            const osc = ctx.createOscillator();
            const gain = ctx.createGain();
            osc.type = "square";
            osc.frequency.value = critical ? 990 : 880;
            gain.gain.setValueAtTime(0.0001, start);
            gain.gain.exponentialRampToValueAtTime(0.25, start + 0.02);
            gain.gain.exponentialRampToValueAtTime(0.0001, start + 0.25);
            osc.connect(gain).connect(ctx.destination);
            osc.start(start);
            osc.stop(start + 0.27);
        }
        setTimeout(() => ctx.close(), count * 350 + 300);
    } catch {
        // The browser may refuse to play sound before the user has clicked the page.
    }
}

export const fpIncidentAlertService = {
    dependencies: ["bus_service", "notification", "action"],

    start(env, { bus_service, notification, action }) {
        bus_service.subscribe("fp_incident_reported", (payload) => {
            const buttons = [];
            if (payload.can_open) {
                buttons.push({
                    name: _t("Open Incident"),
                    primary: true,
                    onClick: () =>
                        action.doAction({
                            type: "ir.actions.act_window",
                            res_model: "fp.incident",
                            res_id: payload.id,
                            views: [[false, "form"]],
                            target: "current",
                        }),
                });
            }
            notification.add(payload.message, {
                title: payload.title,
                type: payload.critical ? "danger" : "warning",
                sticky: true,
                buttons,
            });
            beep(payload.critical);
        });
    },
};

registry.category("services").add("fpIncidentAlert", fpIncidentAlertService);
