import { registry } from "@web/core/registry";

registry.category("web_tour.tours").add("fp_collection_dashboard_tour", {
    steps: () => [
        {
            content: "The four KPI cards are shown",
            trigger: ".o_fcd .o_fcd_kpi[data-key='payout']",
        },
        {
            content: "The collected quantity is shown",
            trigger: ".o_fcd_kpi[data-key='collected'] .o_fcd_value:contains('160')",
        },
        {
            content: "Today's bar is highlighted",
            trigger: ".o_fcd_kpi[data-key='collected'] .o_fcd_daybar_fill.o_fcd_on",
        },
        {
            content: "The load card shows the route codes",
            trigger: ".o_fcd_route_card .o_fcd_route_codes:contains('TA')",
        },
        {
            content: "The load steps are listed",
            trigger: ".o_fcd_steps .o_fcd_step .o_fcd_dot_current",
        },
        {
            content: "The top farmer is highlighted",
            trigger: ".o_fcd_farmers .o_fcd_leader .o_fcd_leader_qty",
        },
        {
            content: "Farmer participation is shown",
            trigger: ".o_fcd_farmers .o_fcd_participation",
        },
        {
            content: "The transit performance card is shown",
            trigger: ".o_fcd_transit .o_fcd_gauge_values",
        },
        {
            content: "Switch transit performance to this month",
            trigger: ".o_fcd_seg button:contains('This month')",
            run: "click",
        },
        {
            content: "This month is selected",
            trigger: ".o_fcd_seg button.o_fcd_seg_on:contains('This month')",
        },
        {
            content: "Filter on centre B",
            trigger: ".o_fcd_filters select[aria-label='Centre']",
            run: "selectByLabel [TB] Tour B",
        },
        {
            content: "Only centre B is counted",
            trigger: ".o_fcd_kpi[data-key='collected'] .o_fcd_value:contains('60')",
        },
        {
            content: "Centre B has no load",
            trigger: ".o_fcd_loads .o_fcd_empty",
        },
        {
            content: "Reset the filters",
            trigger: ".o_fcd_header button[aria-label='Reset filters']",
            run: "click",
        },
        {
            content: "Show the loads in transit",
            trigger: ".o_fcd_tabs button:contains('In transit')",
            run: "click",
        },
        {
            content: "The in transit tab is active",
            trigger: ".o_fcd_tabs button.o_fcd_tab_on:contains('In transit')",
        },
        {
            content: "Search for something that does not exist",
            trigger: ".o_fcd_search input",
            run: "edit nothing-like-this",
        },
        {
            content: "No load matches",
            trigger: ".o_fcd_loads .o_fcd_empty",
        },
        {
            content: "Search for the load of centre A",
            trigger: ".o_fcd_search input",
            run: "edit Tour A",
        },
        {
            content: "Receive the load",
            trigger: ".o_fcd_status .o_fcd_dark_btn:contains('Receive load')",
            run: "click",
        },
        {
            content: "The Centre Arrival transfer opens",
            trigger: ".o_form_view .o_field_widget[name='fp_centre_id']:contains('Tour A')",
        },
        {
            content: "Back to the dashboard",
            trigger: ".o_breadcrumb .o_back_button, .breadcrumb-item.o_back_button",
            run: "click",
        },
        {
            content: "Open the collections from the Collected card",
            trigger: ".o_fcd_kpi[data-key='collected']",
            run: "click",
        },
        {
            content: "The collections list opens",
            trigger: ".o_list_view .o_data_row",
        },
    ],
});
