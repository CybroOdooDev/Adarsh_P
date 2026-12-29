import { Component, useState } from "@odoo/owl";
import { Dropdown } from "@web/core/dropdown/dropdown";
import { DropdownItem } from "@web/core/dropdown/dropdown_item";
import { _t } from "@web/core/l10n/translation";
import { evaluateBooleanExpr } from "@web/core/py_js/py";
import { useService } from "@web/core/utils/hooks";
import { patch } from "@web/core/utils/patch";
import { ListController } from "@web/views/list/list_controller";
import { PARTNER_FIELDS } from "./list";

/** Beside the search of a main list: its filters, quick filters and its total. */
export class FpListTools extends Component {
    static template = "fp_base.ListTools";
    static components = { Dropdown, DropdownItem };
    static props = { list: Object, archInfo: Object, hasSelection: Boolean };

    setup() {
        this.orm = useService("orm");
        this.options = useState({});
        this.quickFilters = this.getQuickFilters();
    }

    get searchModel() {
        return this.env.searchModel;
    }

    get hasSearchMenu() {
        return this.searchModel.searchMenuTypes.size > 0;
    }

    get total() {
        const { list } = this.props;
        const count = list.isGrouped ? list.recordCount : list.count;
        if (count === 1) {
            return _t("Total 1 record");
        }
        const plus = !list.isGrouped && list.hasLimitedCount ? "+" : "";
        return _t("Total %s records", count.toLocaleString() + plus);
    }

    /** The partner and the status, when the list has a column for them. */
    getQuickFilters() {
        const fields = this.searchModel.searchViewFields;
        const columns = this.props.archInfo.columns.filter(
            (col) =>
                col.type === "field" &&
                fields[col.name]?.searchable !== false &&
                !evaluateBooleanExpr(col.column_invisible, this.props.list.evalContext)
        );
        const typeOf = (col) => fields[col.name]?.type;
        const partner = columns.find(
            (col) => PARTNER_FIELDS.includes(col.name) && typeOf(col) === "many2one"
        );
        const status =
            columns.find((col) => col.name === "state" && typeOf(col) === "selection") ||
            columns.find((col) => col.name === "stage_id" && typeOf(col) === "many2one");
        return [partner, status].filter(Boolean).map((col) => ({
            name: col.name,
            type: typeOf(col),
            label: col.label || fields[col.name].string,
        }));
    }

    async loadOptions(filter) {
        if (filter.type === "selection") {
            this.options[filter.name] = this.searchModel.searchViewFields[filter.name].selection.map(
                ([value, label]) => ({ value, label })
            );
            return;
        }
        const groups = await this.orm.call(this.props.list.resModel, "formatted_read_group", [], {
            domain: [...this.searchModel.globalDomain, [filter.name, "!=", false]],
            groupby: [filter.name],
            aggregates: ["__count"],
            order: "__count desc",
            limit: 40,
            context: this.searchModel.globalContext,
        });
        this.options[filter.name] = groups.map((group) => ({
            value: group[filter.name][0],
            label: group[filter.name][1],
        }));
    }

    /** The filter chosen here before, if it still applies. */
    activeItem(filter) {
        return this.searchModel.query
            .map(({ searchItemId }) => this.searchModel.searchItems[searchItemId])
            .find((item) => item?.fpQuickFilter === filter.name);
    }

    clear(filter) {
        const item = this.activeItem(filter);
        if (item) {
            this.searchModel.deactivateGroup(item.groupId);
        }
    }

    apply(filter, option) {
        const active = this.activeItem(filter);
        if (active?.fpValue === option.value) {
            return;
        }
        if (active) {
            // the new choice replaces the old one, in a single search
            this.searchModel.blockNotification = true;
            this.clear(filter);
            this.searchModel.blockNotification = false;
        }
        this.searchModel.createNewFilters([
            {
                description: `${filter.label}: ${option.label}`,
                domain: JSON.stringify([[filter.name, "=", option.value]]),
                fpQuickFilter: filter.name,
                fpValue: option.value,
            },
        ]);
    }

    // The menu belongs to the arrow in the search box, which this button replaces.
    onFiltersPointerDown() {
        this.wasOpen = Boolean(document.querySelector(".o_search_bar_menu"));
    }

    onFiltersClick(ev) {
        if (!this.wasOpen) {
            ev.currentTarget
                .closest(".o_control_panel")
                .querySelector(".o_searchview_dropdown_toggler")
                ?.click();
        }
        this.wasOpen = false;
    }
}

patch(ListController.prototype, {
    /** Read by the template: the lists of other apps have their own `components`. */
    get fpListTools() {
        return FpListTools;
    },
});
