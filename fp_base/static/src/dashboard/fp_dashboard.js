import { Component, onWillStart, useState } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { standardActionServiceProps } from "@web/webclient/actions/action_service";

import { FpDashboardChart } from "./fp_dashboard_chart";

export class FpDashboard extends Component {
    static template = "fp_base.Dashboard";
    static components = { FpDashboardChart };

    static props = { ...standardActionServiceProps };

    setup() {
        this.orm = useService("orm");
        this.actionService = useService("action");
        this.state = useState({ data: null, period: 30, loading: true });
        onWillStart(() => this.load());
    }

    async load() {
        this.state.loading = true;
        this.state.data = await this.orm.call("fp.kpi", "get_dashboard", [this.state.period]);
        this.state.loading = false;
    }

    async setPeriod(days) {
        this.state.period = days;
        await this.load();
    }

    periodLabel(days) {
        return days === 365 ? _t("1 year") : _t("%s days", days);
    }

    formatValue(tile) {
        const value = tile.value;
        const text = Number.isInteger(value)
            ? value.toLocaleString()
            : value.toLocaleString(undefined, { maximumFractionDigits: 1 });
        return tile.unit ? `${text} ${tile.unit}` : text;
    }

    async openCard(card) {
        const action = await this.orm.call("fp.kpi", "action_open", [[card.id], this.state.period]);
        return this.actionService.doAction(action);
    }
}

registry.category("actions").add("fp_base.dashboard", FpDashboard);
