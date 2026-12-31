import { registry } from "@web/core/registry";

// Run by tests/test_ui.py, starting from the default "Top menu" layout.
registry.category("web_tour.tours").add("advanced_backend_theme_settings_tour", {
    steps: () => [
        {
            content: "Open the theme drawer from the top bar",
            trigger: ".o_main_navbar .mbt_theme_settings_button",
            run: "click",
        },
        {
            content: "Preview the Sidebar menu position",
            trigger: ".mbt_panel .mbt_tile[data-value='sidebar']",
            run: "click",
        },
        {
            content: "The sidebar shows at once, without saving",
            trigger: "body.mbt_layout_sidebar .mbt_app_sidebar",
        },
        {
            content: "Cancel",
            trigger: ".mbt_panel .mbt_panel_cancel",
            run: "click",
        },
        {
            content: "The saved layout is back",
            trigger: "body.mbt_layout_top_menu:not(:has(.mbt_app_sidebar)):not(:has(.mbt_panel))",
        },
        {
            content: "Open the drawer again",
            trigger: ".o_main_navbar .mbt_theme_settings_button",
            run: "click",
        },
        {
            content: "Go to the Colours tab",
            trigger: ".mbt_panel .mbt_panel_tab[data-tab='colours']",
            run: "click",
        },
        {
            content: "Pick the Forest template",
            trigger: ".mbt_panel .mbt_tile[data-value='forest']",
            run: "click",
        },
        {
            content: "The new colour is previewed",
            trigger: "style#mbt_preview_css:not(:visible):contains('--mbt-primary: #2e6b4f;')",
        },
        {
            content: "Save",
            trigger: ".mbt_panel .mbt_panel_save",
            run: "click",
        },
        {
            content: "The drawer closes",
            trigger: "body:not(:has(.mbt_panel)) .o_main_navbar",
        },
    ],
});
