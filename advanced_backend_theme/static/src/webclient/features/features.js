import { Component, markRaw, onMounted, onWillUnmount, proxy, useListener, usePlugin } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { SIZES } from "@web/core/ui/ui_utils";
import { useService } from "@web/core/utils/hooks";
import { patch } from "@web/core/utils/patch";
import { FormController } from "@web/views/form/form_controller";
import { FormRenderer } from "@web/views/form/form_renderer";
import { X2ManyField } from "@web/views/fields/x2many/x2many_field";
import { ListRenderer } from "@web/views/list/list_renderer";
import { getFormattedValue } from "@web/views/utils";
import { FormViewDialog } from "@web/views/view_dialogs/form_view_dialog";
import { ThemePlugin } from "../theme/theme_plugin";
import { PrintPreviewDialog, printPreviewHandler } from "./print_preview";

/**
 * Step 5 features, each switched on in the theme drawer:
 * chatter position, search in one2many lines, record preview from lists
 * and print preview (print_preview.js).
 */

/** Lines needed before the line search box shows. */
export const LINE_SEARCH_MIN_LINES = 5;

// ---------------------------------------------------------------------------
// Chatter position
// ---------------------------------------------------------------------------

patch(FormRenderer.prototype, {
    setup() {
        super.setup();
        this.mbtTheme = usePlugin(ThemePlugin);
    },

    /** The mail module decides where the chatter goes; adjust its choice. */
    mailLayout(hasAttachmentContainer) {
        const layout = super.mailLayout(hasAttachmentContainer);
        const position = this.mbtTheme.state.values.chatter_position;
        if (position === "bottom") {
            return { SIDE_CHATTER: "BOTTOM_CHATTER", EXTERNAL_COMBO_XXL: "EXTERNAL_COMBO" }[layout] || layout;
        }
        if (position === "side" && !this.env.inDialog && this.uiService.size >= SIZES.XL) {
            return { BOTTOM_CHATTER: "SIDE_CHATTER", EXTERNAL_COMBO: "EXTERNAL_COMBO_XXL" }[layout] || layout;
        }
        return layout;
    },
});

patch(FormController.prototype, {
    setup() {
        super.setup();
        this.mbtTheme = usePlugin(ThemePlugin);
    },

    /** Beside the form from 1200px: use the wide form layout from there. */
    get className() {
        const result = super.className;
        const size = this.ui.size;
        if (
            this.mbtTheme.state.values.chatter_position === "side" &&
            !this.env.inDialog &&
            size >= SIZES.XL &&
            size < SIZES.XXL
        ) {
            result["o_xxl_form_view h-100"] = true;
        }
        return result;
    },
});

// ---------------------------------------------------------------------------
// Line search (one2many lists)
// ---------------------------------------------------------------------------
// Many apps copy the list templates (t-inherit-mode="primary") before this
// module loads, so nothing here relies on extending them: the search box is
// in the x2many field's control panel and rows are hidden through
// getRowClass().

/** The search term of each one2many list shown, by list. */
const lineSearches = new WeakMap();

/** What a row shows in the given columns, in lower case. */
export function recordText(record, columns) {
    const parts = [];
    // <column> groups hold several fields in one list column.
    const fieldColumns = columns.flatMap((column) =>
        column.type === "column_group" ? column.fields : [column]
    );
    for (const column of fieldColumns) {
        if (column.type !== "field" || !(column.name in record.fields)) {
            continue;
        }
        let text;
        try {
            text = column.options?.enable_formatting === false
                ? record.data[column.name]
                : getFormattedValue(record, column.name, column);
        } catch {
            const value = record.data[column.name];
            text = value?.display_name ?? (Array.isArray(value) ? value[1] : value);
        }
        if (text !== false && text !== null && text !== undefined && typeof text !== "object") {
            parts.push(String(text));
        }
    }
    return parts.join(" ").toLowerCase();
}

function matches(record, columns, term) {
    return !term || record.isNew || record.isInEdition || recordText(record, columns).includes(term);
}

patch(X2ManyField.prototype, {
    setup() {
        super.setup();
        this.mbtTheme = usePlugin(ThemePlugin);
        this.mbtLineSearch = proxy({ term: "" });
    },

    get mbtColumns() {
        return this.archInfo.columns || [];
    },

    get mbtShowLineSearch() {
        const list = this.list;
        const show =
            this.props.viewMode === "list" &&
            Boolean(this.mbtTheme.state.values.line_search) &&
            (Boolean(this.mbtLineSearch.term) || list.records.length >= LINE_SEARCH_MIN_LINES);
        if (show) {
            lineSearches.set(list, { search: this.mbtLineSearch, columns: this.mbtColumns });
        } else {
            lineSearches.delete(list);
        }
        return show;
    },

    get mbtSearchTerm() {
        return this.mbtLineSearch.term.trim().toLowerCase();
    },

    get mbtMatchCount() {
        const term = this.mbtSearchTerm;
        return this.list.records.filter((record) => matches(record, this.mbtColumns, term)).length;
    },

    mbtSetSearchTerm(value) {
        this.mbtLineSearch.term = value;
    },

    mbtClearSearch(ev) {
        this.mbtLineSearch.term = "";
        ev.currentTarget.closest(".mbt_line_search")?.querySelector("input")?.focus();
    },
});

// ---------------------------------------------------------------------------
// Rows: line search filter, record preview hover
// ---------------------------------------------------------------------------

/** The row the record preview button is shown for. */
export const previewTarget = proxy({ renderer: null, recordId: null, top: 0, left: 0 });

patch(ListRenderer.prototype, {
    setup() {
        super.setup();
        this.mbtTheme = usePlugin(ThemePlugin);
        this.mbtDialog = useService("dialog");
        onMounted(() => {
            const root = this.rootRef();
            root?.addEventListener("mouseover", (ev) => this.mbtOnRowHover(ev));
            root?.addEventListener("mouseleave", () => hidePreviewButton(this, 200));
        });
        onWillUnmount(() => {
            if (previewTarget.renderer === this) {
                previewTarget.renderer = null;
                previewTarget.recordId = null;
            }
        });
    },

    getRowClass(record) {
        const classes = super.getRowClass(record);
        const lineSearch = this.isX2Many && lineSearches.get(this.props.list);
        if (lineSearch) {
            const term = lineSearch.search.term.trim().toLowerCase();
            if (!matches(record, lineSearch.columns, term)) {
                return `${classes} d-none`;
            }
        }
        return classes;
    },

    get mbtCanPreview() {
        return !this.isX2Many && !this.env.inDialog && Boolean(this.mbtTheme.state.values.record_preview);
    },

    mbtOnRowHover(ev) {
        if (!this.mbtCanPreview) {
            return;
        }
        // Not on the sample records shown in empty views.
        const row = !ev.target.closest(".o_view_sample_data") && ev.target.closest("tr.o_data_row");
        const record = row && this.mbtFindRecord(row.dataset.id);
        if (!record?.resId) {
            hidePreviewButton(this, 0);
            return;
        }
        clearTimeout(hideTimeout);
        const rowRect = row.getBoundingClientRect();
        const rootRect = this.rootRef().getBoundingClientRect();
        previewTarget.renderer = markRaw(this);
        previewTarget.recordId = record.id;
        previewTarget.top = rowRect.top + rowRect.height / 2;
        previewTarget.left = Math.min(rowRect.right, rootRect.right);
    },

    mbtFindRecord(id) {
        const find = (list) => {
            for (const record of list.records || []) {
                if (record.id === id) {
                    return record;
                }
            }
            for (const group of list.groups || []) {
                const found = group.list && find(group.list);
                if (found) {
                    return found;
                }
            }
            return null;
        };
        return find(this.props.list);
    },

    mbtOpenPreview(recordId) {
        const record = this.mbtFindRecord(recordId);
        if (!record?.resId) {
            return;
        }
        const name = record.data.display_name || record.data.name;
        this.mbtDialog.add(FormViewDialog, {
            resModel: record.resModel,
            resId: record.resId,
            context: record.context,
            title: typeof name === "string" && name ? name : _t("Preview"),
            preventCreate: true,
            size: "lg",
            // Changes saved in the pop-up show in the list.
            onRecordSaved: () => record.model.load(),
        });
    },
});

let hideTimeout;
function hidePreviewButton(renderer, delay) {
    clearTimeout(hideTimeout);
    hideTimeout = setTimeout(() => {
        if (previewTarget.renderer === renderer) {
            previewTarget.renderer = null;
            previewTarget.recordId = null;
        }
    }, delay);
}

/** The eye button, drawn once above the page next to the hovered row. */
export class RecordPreviewButton extends Component {
    static template = "advanced_backend_theme.RecordPreviewButton";

    setup() {
        this.target = previewTarget;
        const hide = () => {
            previewTarget.renderer = null;
            previewTarget.recordId = null;
        };
        // The button is placed once: hide it when the page scrolls under it.
        useListener(document, "scroll", hide, { capture: true });
    }

    get style() {
        return `top: ${this.target.top}px; left: ${this.target.left}px;`;
    }

    onEnter() {
        clearTimeout(hideTimeout);
    }

    onLeave() {
        if (this.target.renderer) {
            hidePreviewButton(this.target.renderer, 200);
        }
    }

    open() {
        const { renderer, recordId } = this.target;
        this.target.renderer = null;
        this.target.recordId = null;
        renderer?.mbtOpenPreview(recordId);
    }
}

registry.category("main_components").add("advanced_backend_theme.RecordPreviewButton", {
    Component: RecordPreviewButton,
});

// ---------------------------------------------------------------------------
// Print preview
// ---------------------------------------------------------------------------

registry.category("ir.actions.report handlers").add("advanced_backend_theme.print_preview", printPreviewHandler);

export { PrintPreviewDialog };
