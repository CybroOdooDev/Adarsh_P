import { Component } from "@odoo/owl";
import { ConfirmationDialog, deleteConfirmationMessage } from "@web/core/confirmation_dialog/confirmation_dialog";
import { DropdownItem } from "@web/core/dropdown/dropdown_item";
import { _t } from "@web/core/l10n/translation";
import { usePopover } from "@web/core/popover/popover_hook";
import { useService } from "@web/core/utils/hooks";
import { ListRenderer } from "@web/views/list/list_renderer";
import { patch } from "@web/core/utils/patch";

/**
 * The main lists are one bordered table on a white panel (see list.scss). A row
 * has a lead: its first text in bold behind a circle with the initials, or the
 * partner on the documents below. The last column has the actions of the row.
 */
const DOCUMENT_MODELS = new Set([
    "purchase.order",
    "purchase.bill.union",
    "sale.order",
    "account.move",
    "account.payment",
    "stock.picking",
    "repair.order",
    "pos.order",
    "carcass.intake",
    "fp.audit",
    "fp.complaint",
    "fp.farmer.collection",
    "fp.farmer.deduction",
    "fp.quality.coa",
    "gate.entry",
    "intake.grading",
    "livestock.intake",
    "supplier.audit",
    "supplier.certificate",
    "supplier.risk.assessment",
    "supplier.scorecard",
    "vendor.approval",
    "weighbridge.ticket",
]);
export const PARTNER_FIELDS = ["partner_id", "vendor_id", "supplier_id", "farmer_id", "customer_id"];
const LEAD_TYPES = ["char", "many2one"];
/** Widgets that draw something of their own: they are no lead. */
const NO_LEAD_WIDGETS = ["handle", "image", "badge", "url", "color", "priority"];
/** A single word with digits, e.g. WH/IN/00012: a reference has no initials. */
const REFERENCE = /^\S*\d{2,}\S*$/;

function textOf(record, name) {
    const value = record.data[name];
    return (value && typeof value === "object" ? value.display_name : value) || "";
}

function initials(text) {
    const words = String(text).match(/[\p{L}\p{N}]+/gu) || [];
    return words.slice(0, 2).map((word) => [...word][0]).join("").toUpperCase();
}

/** A column that keeps at least `min` px when the page is narrow. */
function withMinWidth(column, min) {
    return column.attrs?.width
        ? column
        : { ...column, field: { ...column.field, listViewWidth: [Math.round(min)] } };
}

/** Menu behind the three dots of a row. */
export class FpRowMenu extends Component {
    static template = "fp_base.RowMenu";
    static components = { DropdownItem };
    static props = { items: Array, close: Function };

    select(item) {
        this.props.close();
        item.run();
    }
}

patch(ListRenderer.prototype, {
    setup() {
        super.setup(...arguments);
        this.fpDialog = useService("dialog");
        this.fpRowMenu = usePopover(FpRowMenu, {
            position: "bottom-end",
            arrow: false,
            popoverClass: "o_fp_row_menu",
        });
    },

    // ------------------------------------------------------ actions of a row
    /** What the rows offer. Lists edited in place do not open their records. */
    get fpActions() {
        const { create, duplicate, delete: remove } = this.activeActions;
        return {
            open: !this.props.editable && !this.props.archInfo.noOpen,
            duplicate: Boolean(create && duplicate),
            remove: Boolean(remove),
        };
    },

    get _fpHasActions() {
        return (
            !this.isX2Many &&
            !this.env.inDialog &&
            !this.uiService.isSmall &&
            this.props.allowSelectors &&
            Object.values(this.fpActions).some(Boolean)
        );
    },

    fpOpen(record, newWindow = false) {
        this.props.openRecord(record, { newWindow });
    },

    async fpDuplicate(record) {
        if (this.fpDuplicating) {
            return; // a double click makes one copy
        }
        this.fpDuplicating = true;
        try {
            await this.props.list.duplicateRecords([record]);
            this.notificationService.add(_t("Record duplicated"), { type: "success" });
        } finally {
            this.fpDuplicating = false;
        }
    },

    fpRemove(record) {
        this.fpDialog.add(ConfirmationDialog, {
            title: _t("Delete this record?"),
            body: deleteConfirmationMessage,
            confirmLabel: _t("Delete"),
            confirmClass: "btn-danger",
            confirm: () => this.props.list.deleteRecords([record]),
            cancelLabel: _t("No, keep it"),
            cancel: () => {},
        });
    },

    fpOpenRowMenu(ev, record) {
        const { open, duplicate, remove } = this.fpActions;
        const items = [];
        if (open) {
            items.push(
                { icon: "fa-folder-open-o", label: _t("Open"), run: () => this.fpOpen(record) },
                { icon: "fa-external-link", label: _t("Open in new tab"), run: () => this.fpOpen(record, true) }
            );
        }
        if (duplicate) {
            items.push({ icon: "fa-clone", label: _t("Duplicate"), run: () => this.fpDuplicate(record) });
        }
        if (remove) {
            items.push({ icon: "fa-trash-o", label: _t("Delete"), danger: true, run: () => this.fpRemove(record) });
        }
        this.fpRowMenu.open(ev.currentTarget, { items });
    },

    // ------------------------------------------------------ columns
    getActiveColumns() {
        const columns = super.getActiveColumns();
        this._fpSetLead(columns);
        if (this.isX2Many) {
            return columns;
        }
        if (this._fpHasActions) {
            // a column of buttons, filled in list.xml
            const count = 1 + Number(this.fpActions.duplicate);
            columns.push({
                type: "button_group",
                id: "fp_actions",
                buttons: [],
                fpActions: true,
                attrs: { width: `${Math.max(count * 34, 60)}px` },
            });
        }
        return columns.map((column) => {
            if (column.type === "field" && column.name === "name" && column.id !== this.fpLead?.id) {
                // references are read as a whole
                const texts = this._fpRecords(this.props.list).map((record) => textOf(record, "name"));
                const longest = Math.max(0, ...texts.filter((x) => REFERENCE.test(x)).map((x) => x.length));
                return longest ? withMinWidth(column, Math.min(longest * 8.5 + 8, 170)) : column;
            }
            if (column.id === this.fpLead?.id) {
                return withMinWidth(column, this.fpLead.avatar ? 180 : 110);
            }
            if (column.type === "field" && column.widget === "badge") {
                // room for the longest status in its pill
                const labels = this.props.list.fields[column.name]?.selection || [];
                const longest = Math.max(0, ...labels.map(([, label]) => label.length));
                return longest > 8 ? withMinWidth(column, Math.min(longest * 7.5 + 24, 150)) : column;
            }
            return column;
        });
    },

    /** Picks the column that leads the rows. */
    _fpSetLead(columns) {
        this.fpLead = null;
        if (this.isX2Many) {
            return;
        }
        const list = this.props.list;
        const isField = (col) => col.type === "field" && col.name in list.fields;
        if (DOCUMENT_MODELS.has(list.resModel) && !this.props.editable) {
            const partner = columns.find(
                (col) =>
                    isField(col) &&
                    PARTNER_FIELDS.includes(col.name) &&
                    list.fields[col.name].type === "many2one"
            );
            const records = this._fpRecords(list);
            const named = partner && records.filter((record) => textOf(record, partner.name));
            // e.g. internal transfers have no contact: the reference leads then
            if (partner && (!records.length || named.length >= records.length * 0.8)) {
                this.fpLead = { id: partner.id, avatar: true };
                return;
            }
        }
        const lead = columns.find(
            (col) =>
                isField(col) &&
                LEAD_TYPES.includes(list.fields[col.name].type) &&
                !NO_LEAD_WIDGETS.includes(col.widget)
        );
        if (lead) {
            const hasImage = columns.some((col) => isField(col) && col.widget === "image");
            const texts = this._fpRecords(list).map((record) => textOf(record, lead.name));
            this.fpLead = {
                id: lead.id,
                avatar:
                    !hasImage &&
                    !this.props.editable &&
                    !(lead.widget || "").includes("avatar") &&
                    !texts.some((text) => REFERENCE.test(text)),
            };
        }
    },

    /** Loaded records of the list, those of its open groups included. */
    _fpRecords(list) {
        return list.isGrouped
            ? list.groups.flatMap((group) => this._fpRecords(group.list))
            : list.records;
    },

    getCellClass(column, record) {
        const classes = super.getCellClass(column, record);
        if (this.isX2Many || column.type !== "field") {
            return classes;
        }
        if (this.fpLead?.id === column.id && this.fpLead.avatar) {
            return `${classes} o_fp_lead o_fp_lead_avatar`;
        }
        if (LEAD_TYPES.includes(column.fieldType) && REFERENCE.test(textOf(record, column.name))) {
            return column.name === "name" || this.fpLead?.id === column.id
                ? `${classes} o_fp_reference`
                : classes;
        }
        if (this.fpLead?.id === column.id) {
            return `${classes} o_fp_lead`;
        }
        if (column.widget === "badge" && record.data[column.name] === "sent") {
            return `${classes} o_fp_sent`;
        }
        return classes;
    },

    /** Initials in front of the lead of a row. */
    fpInitials(column, record) {
        return this.fpLead?.id === column.id && this.fpLead.avatar && !record.isInEdition
            ? initials(textOf(record, column.name))
            : "";
    },

    /** An open deadline: the field is empty, or hidden once the document is done. */
    fpNoDeadline(column, record, isInvisible) {
        return (
            !this.isX2Many &&
            !record.isInEdition &&
            (column.name.includes("deadline") ||
                (record.resModel === "purchase.order" && column.name === "date_order")) &&
            ["date", "datetime"].includes(this.props.list.fields[column.name]?.type) &&
            (isInvisible || !record.data[column.name])
        );
    },

    /** An empty user of a row reads "Unassigned". */
    fpIsUnassigned(column, record) {
        const field = this.props.list.fields[column.name];
        return (
            !this.isX2Many &&
            !record.isInEdition &&
            field?.type === "many2one" &&
            field.relation === "res.users" &&
            !record.data[column.name]
        );
    },
});
