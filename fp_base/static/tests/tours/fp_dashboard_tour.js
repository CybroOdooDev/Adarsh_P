import { registry } from "@web/core/registry";

registry.category("web_tour.tours").add("fp_dashboard_tour", {
    steps: () => [
        {
            content: "Dashboard sections are shown",
            trigger: ".o_fp_dashboard .o_fp_dashboard_section[data-section='quality']",
        },
        {
            content: "A tile shows the open hold count",
            trigger: ".o_fp_tile[data-code='open_holds'] .o_fp_tile_value:contains('1')",
        },
        {
            content: "A chart is drawn",
            trigger: ".o_fp_chart[data-code='holds_by_reason'] canvas",
        },
        {
            content: "Change the period",
            trigger: ".o_fp_dashboard_header button:contains('7 days')",
            run: "click",
        },
        {
            content: "The 7 day button is now active",
            trigger: ".o_fp_dashboard_header button.btn-primary:contains('7 days')",
        },
        {
            content: "Open a chart's records",
            trigger: ".o_fp_chart[data-code='holds_by_reason'] .o_fp_chart_open",
            run: "click",
        },
        {
            content: "The chart records list opens",
            trigger: ".o_list_view",
        },
        {
            content: "Back to the dashboard",
            trigger: ".o_breadcrumb .o_back_button, .breadcrumb-item.o_back_button",
            run: "click",
        },
        {
            content: "Dashboard is shown again",
            trigger: ".o_fp_tile[data-code='open_holds']",
        },
        {
            content: "Open the tile list",
            trigger: ".o_fp_tile[data-code='open_holds']",
            run: "click",
        },
        {
            content: "The hold list opens",
            trigger: ".o_list_view .o_data_row",
        },
    ],
});
