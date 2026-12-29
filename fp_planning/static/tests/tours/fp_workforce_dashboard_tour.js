import { registry } from "@web/core/registry";

registry.category("web_tour.tours").add("fp_workforce_dashboard_tour", {
    steps: () => [
        {
            content: "Choose the shift",
            trigger: ".o_fpp_workforce .o_fpp_filters select[aria-label='Shift']",
            run: "selectByLabel Dash Morning",
        },
        {
            content: "The donut draws the leave",
            trigger: ".o_fpp_donut .o_fpp_arc[data-key='leave']",
        },
        {
            content: "Half of the shifts are published",
            trigger: ".o_fpp_gauge[data-key='published'] b:contains('50%')",
        },
        {
            content: "The hours of the role are listed",
            trigger: ".o_fpp_roles .o_fpp_rank:contains('Dash Oven Operator')",
        },
        {
            content: "The week shows the two planned shifts, one of them to publish",
            trigger: ".o_fpp_week .o_fpp_heat_cell:contains('2'):has(i)",
        },
        {
            content: "Someone in the crew is on leave",
            trigger: ".o_fpp_check[data-key='hold']",
        },
        {
            content: "Open the crew",
            trigger: ".o_fpp_crews tbody tr:contains('Dash Oven')",
            run: "click",
        },
        {
            content: "Confirm the crew",
            trigger: ".o_form_view button[name='action_confirm']",
            run: "click",
        },
        {
            content: "The crew is confirmed",
            trigger: ".o_form_view button[name='action_done']",
        },
        {
            content: "Back to the dashboard",
            trigger: ".o_breadcrumb .o_back_button, .breadcrumb-item.o_back_button",
            run: "click",
        },
        {
            content: "The night shift has no plan",
            trigger: ".o_fpp_filters select[aria-label='Shift']",
            run: "selectByLabel Dash Night",
        },
        {
            content: "Add shifts",
            trigger: ".o_fpp_start .o_fpp_primary",
            run: "click",
        },
        {
            content: "The wizard opens",
            trigger: ".modal button[name='action_create_shifts']",
        },
        {
            content: "Close it",
            trigger: ".modal footer button.btn-secondary",
            run: "click",
        },
        {
            content: "Back on the dashboard",
            trigger: "body:not(:has(.modal)) .o_fpp_start",
        },
    ],
});
