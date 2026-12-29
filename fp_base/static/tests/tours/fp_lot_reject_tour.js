import { registry } from "@web/core/registry";

registry.category("web_tour.tours").add("fp_lot_reject_tour", {
    steps: () => [
        {
            content: "Lot form opens",
            trigger: ".o_form_view .o_statusbar_status",
        },
        {
            content: "Click Reject",
            trigger: ".o_form_statusbar button:contains('Reject')",
            run: "click",
        },
        {
            content: "The reason dialog opens",
            trigger: ".modal .o_field_widget[name='reason'] textarea, .modal .o_field_widget[name='reason'] input",
            run: "edit Mould found",
        },
        {
            content: "Confirm",
            trigger: ".modal-footer button:contains('Confirm')",
            run: "click",
        },
        {
            content: "Lot is rejected",
            trigger: ".o_statusbar_status .o_arrow_button_current:contains('Rejected')",
        },
        {
            content: "Form is clean",
            trigger: ".o_form_status_indicator_buttons.invisible:not(:visible)",
        },
    ],
});
