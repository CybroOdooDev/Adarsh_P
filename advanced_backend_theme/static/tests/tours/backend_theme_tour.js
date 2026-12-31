import { registry } from "@web/core/registry";

// Run by tests/test_ui.py with the "sidebar" layout.
registry.category("web_tour.tours").add("advanced_backend_theme_tour", {
    steps: () => [
        {
            content: "The sidebar lists the apps; open Settings",
            trigger: ".mbt_app_sidebar a.mbt_sidebar_app[data-menu-xmlid='base.menu_administration']",
            run: "click",
        },
        {
            content: "Settings is marked active and its menus are listed",
            trigger: ".mbt_app_sidebar li.mbt_active .mbt_sidebar_sections a",
        },
        {
            content: "Wait for the Settings screen before leaving it",
            trigger: ".o_action_manager .o_base_settings_view",
            timeout: 30000,
        },
        {
            content: "Back to the home dashboard",
            trigger: ".mbt_app_sidebar a.mbt_sidebar_app[data-menu-xmlid='advanced_backend_theme.menu_dashboard_root']",
            run: "click",
        },
        {
            content: "The dashboard shows the user's activities",
            trigger: ".mbt_dashboard .mbt_db_stat_overdue",
        },
        {
            content: "Switch the dashboard to this year",
            trigger: ".mbt_dashboard .mbt_db_period[data-period='this_year']",
            run: "click",
        },
        {
            content: "The period is applied",
            trigger: ".mbt_dashboard .mbt_db_period.active[data-period='this_year']",
        },
        {
            content: "Switch to dark mode",
            trigger: "html[data-theme='light'] .mbt_color_scheme_toggle",
            run: "click",
            expectUnloadPage: true,
        },
        {
            content: "The page reloads dark",
            trigger: "html[data-theme='dark'] .mbt_app_sidebar",
        },
    ],
});
