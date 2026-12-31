import { Component, onMounted, proxy, signal, t, useProps, usePlugin } from "@odoo/owl";
import { Dialog } from "@web/core/dialog/dialog";
import { rpc } from "@web/core/network/rpc";
import { user } from "@web/core/user";
import { downloadReport, getReportUrl } from "@web/webclient/actions/reports/utils";
import { ThemePlugin } from "../theme/theme_plugin";

/**
 * PDF reports open in a pop-up first, with Print and Download buttons,
 * instead of being downloaded straight away.
 */
export class PrintPreviewDialog extends Component {
    static template = "advanced_backend_theme.PrintPreviewDialog";
    static components = { Dialog };
    props = useProps({
        close: t.function(),
        action: t.object(),
        url: t.string(),
        notify: t.function(),
    });

    frame = signal.ref();

    setup() {
        this.state = proxy({ loaded: false, downloading: false });
        onMounted(() => {
            this.frame().addEventListener("load", () => (this.state.loaded = true), { once: true });
        });
    }

    get title() {
        return this.props.action.display_name || this.props.action.name || "";
    }

    print() {
        this.frame().contentWindow.focus();
        this.frame().contentWindow.print();
    }

    async download() {
        this.state.downloading = true;
        try {
            const context = { ...user.context, ...(this.props.action.context || {}) };
            const { success, message } = await downloadReport(rpc, this.props.action, "pdf", context);
            if (!success && message) {
                this.props.notify(message);
            }
        } finally {
            this.state.downloading = false;
        }
        this.props.close();
    }
}

/** The URL that shows the PDF inline. */
export function previewUrl(action) {
    let url = getReportUrl(action, "pdf");
    if (!url.includes("context=")) {
        const context = { ...user.context, ...(action.context || {}) };
        url += `${url.includes("?") ? "&" : "?"}context=${encodeURIComponent(JSON.stringify(context))}`;
    }
    return url;
}

/**
 * "ir.actions.report handlers" entry. Returns true when the preview took the
 * report over; false lets Odoo download it as usual.
 */
export async function printPreviewHandler(action, options, env) {
    // Read the setting before any await: plugins are only reachable then.
    const theme = usePlugin(ThemePlugin);
    if (!theme.state.values.print_preview || action.report_type !== "qweb-pdf") {
        return false;
    }
    // Same check as Odoo's download: without a working PDF engine, let
    // Odoo fall back to its HTML version.
    downloadReport.reportingEngineStatusProm ||= rpc("/report/get_pdf_engine_state", {});
    const status = await downloadReport.reportingEngineStatusProm;
    if (!["ok", "upgrade"].includes(status)) {
        return false;
    }
    const { dialog, notification } = env.services;
    dialog.add(PrintPreviewDialog, {
        action,
        url: previewUrl(action),
        notify: (message) => notification.add(message, { type: "warning" }),
    });
    return true;
}
