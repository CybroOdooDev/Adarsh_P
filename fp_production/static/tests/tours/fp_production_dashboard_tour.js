import { registry } from "@web/core/registry";

registry.category("web_tour.tours").add("fp_production_dashboard_tour", {
    steps: () => [
        {
            content: "The hero greets the user",
            trigger: ".o_fpp .o_fpp_hero h1 .o_fpp_name",
        },
        {
            content: "One order is in progress",
            trigger: ".o_fpp_legend_row[data-key='in_progress'] b:contains('1')",
        },
        {
            content: "The donut draws the order in progress",
            trigger: ".o_fpp_donut .o_fpp_arc[data-key='in_progress']",
        },
        {
            content: "The circle gauge of the stages is filled",
            trigger: ".o_fpp_gauge[data-key='stages'] .o_fpp_ring_fill",
        },
        {
            content: "The order produced today is counted",
            trigger: ".o_fpp_tile[data-key='produced'] .o_fpp_figure:contains('1')",
        },
        {
            content: "Today's bar is highlighted",
            trigger: ".o_fpp_columns .o_fpp_column.o_fpp_today .o_fpp_col_value em:contains('1')",
        },
        {
            content: "The top product is listed",
            trigger: ".o_fpp_top .o_fpp_rank:contains('Nutty Biscuit')",
        },
        {
            content: "The running order shows its current stage",
            trigger: ".o_fpp_table tbody tr:contains('Mixing') .o_fpp_badge:contains('In progress')",
        },
        {
            content: "The finished-goods check waits",
            trigger: ".o_fpp_check[data-key='checks'] b:contains('1')",
        },
        {
            content: "The board shows the running work center",
            trigger: ".o_fpp_station[data-status='running']:contains('Mixing')",
        },
        {
            content: "The OEE has its rings",
            trigger: ".o_fpp_oee .o_fpp_rings .o_fpp_ring_b",
        },
        {
            content: "Switch to the last 30 days",
            trigger: ".o_fpp_periods button:contains('Last 30 days')",
            run: "click",
        },
        {
            content: "The last 30 days are selected",
            trigger: ".o_fpp_periods button.o_fpp_on:contains('Last 30 days')",
        },
        {
            content: "Filter on line 3, where nothing runs",
            trigger: ".o_fpp_filters select[aria-label='Production line']",
            run: "selectByLabel Line 3",
        },
        {
            content: "No order is running on line 3",
            trigger: ".o_fpp_running .o_fpp_empty",
        },
        {
            content: "Back to all lines",
            trigger: ".o_fpp_filters select[aria-label='Production line']",
            run: "selectByLabel All production lines",
        },
        {
            content: "Open the running order",
            trigger: ".o_fpp_table tbody tr:contains('Mixing')",
            run: "click",
        },
        {
            content: "The manufacturing order opens",
            trigger: ".o_form_view .o_field_widget[name='fp_workcenter_id']",
        },
        {
            content: "Back to the dashboard",
            trigger: ".o_breadcrumb .o_back_button, .breadcrumb-item.o_back_button",
            run: "click",
        },
        {
            content: "Open the orders in progress",
            trigger: ".o_fpp_legend_row[data-key='in_progress']",
            run: "click",
        },
        {
            content: "The list of orders opens",
            trigger: ".o_list_view .o_data_row",
        },
    ],
});
