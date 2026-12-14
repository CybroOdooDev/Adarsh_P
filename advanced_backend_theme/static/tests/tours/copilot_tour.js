import { registry } from "@web/core/registry";

// Run by tests/test_copilot.py with the copilot on and Claude replaced by a
// scripted answer that links to a partner.
registry.category("web_tour.tours").add("advanced_backend_theme_copilot_tour", {
    steps: () => [
        {
            content: "Open the copilot",
            trigger: ".o_main_navbar .mbt_copilot_button",
            run: "click",
        },
        {
            content: "Suggestions show in an empty chat",
            trigger: ".mbt_copilot .mbt_copilot_suggestion",
        },
        {
            content: "Ask a question",
            trigger: ".mbt_copilot textarea[name=question]",
            run: "edit Which partner is it?",
        },
        {
            content: "Send it",
            trigger: ".mbt_copilot .mbt_copilot_send:enabled",
            run: "click",
        },
        {
            content: "The question shows",
            trigger: ".mbt_copilot_msg_user:contains(Which partner is it?)",
        },
        {
            content: "Follow the link in the answer",
            trigger: ".mbt_copilot_msg_assistant a:contains(MBT Copilot Partner)",
            run: "click",
        },
        {
            content: "The partner opens; the copilot stays open",
            trigger: ".o_control_panel:contains(MBT Copilot Partner):has(.o_form_status_indicator, .o_breadcrumb)",
        },
        {
            content: "The chat is still there",
            trigger: ".mbt_copilot .mbt_copilot_msg_assistant",
        },
        {
            content: "Start a new chat",
            trigger: ".mbt_copilot .mbt_copilot_new",
            run: "click",
        },
        {
            content: "The chat is empty again",
            trigger: ".mbt_copilot:not(:has(.mbt_copilot_msg)) .mbt_copilot_suggestion",
        },
        {
            content: "Close it",
            trigger: ".mbt_copilot button[aria-label=Close]",
            run: "click",
        },
        {
            content: "Closed",
            trigger: "body:not(:has(.mbt_copilot))",
        },
        // Settings in the theme drawer
        {
            content: "Open the theme drawer",
            trigger: ".o_main_navbar .mbt_theme_settings_button",
            run: "click",
        },
        {
            content: "Go to Features",
            trigger: ".mbt_panel .mbt_panel_tab:contains(Features)",
            run: "click",
        },
        {
            content: "The saved key shows only by its end",
            trigger: ".mbt_copilot_settings input[name=copilot_api_key][placeholder*='1234']",
        },
        {
            content: "Choose Sonnet",
            trigger: ".mbt_copilot_settings select[name=copilot_model]",
            run: "select claude-sonnet-5-5",
        },
        {
            content: "Test the connection",
            trigger: ".mbt_copilot_settings .mbt_copilot_test",
            run: "click",
        },
        {
            content: "The chosen model answers",
            trigger: ".mbt_copilot_settings .text-success:contains(claude-sonnet-5-5)",
        },
        {
            content: "Cancel",
            trigger: ".mbt_panel .mbt_panel_cancel",
            run: "click",
        },
        {
            content: "Drawer closed",
            trigger: "body:not(:has(.mbt_panel))",
        },
    ],
});
