import { registry } from "@web/core/registry";

// Run by tests/test_ui.py at the test browser's 1366px width, with the
// chatter set beside the form and record preview switched on.
registry.category("web_tour.tours").add("advanced_backend_theme_features_tour", {
    steps: () => [
        // Record preview
        {
            content: "Hover a partner in the list",
            trigger: ".o_list_renderer tr.o_data_row:contains(MBT Preview Partner) td.o_data_cell",
            run: "hover",
        },
        {
            content: "Open the preview",
            trigger: ".mbt_record_preview_btn",
            run: "click",
        },
        {
            content: "The record opens in a pop-up, over the list",
            trigger: ".modal:contains(MBT Preview Partner) .o_form_view",
        },
        {
            content: "Close the pop-up",
            trigger: ".modal .modal-header .btn-close",
            run: "click",
        },
        {
            content: "Back on the list",
            trigger: "body:not(:has(.modal)) .o_list_renderer",
        },
        // Chatter beside the form below Odoo's own breakpoint
        {
            content: "Open the partner",
            trigger: ".o_list_renderer tr.o_data_row:contains(MBT Preview Partner) td.o_data_cell",
            run: "click",
        },
        {
            content: "The chatter is beside the form",
            trigger: ".o_form_view.o_xxl_form_view .o-mail-Form-chatter.o-aside",
        },
    ],
});

// Line search, on the fields of a model (a long one2many list, 40 per page).
registry.category("web_tour.tours").add("advanced_backend_theme_line_search_tour", {
    steps: () => [
        {
            content: "The search box is above the fields",
            trigger: ".o_field_x2many .mbt_line_search_input",
            run: "edit boolean",
        },
        {
            content: "Matching lines stay",
            trigger: ".o_field_x2many .o_data_row:not(.d-none):contains(boolean)",
        },
        {
            content: "Other lines are hidden",
            trigger: ".o_field_x2many .o_data_row.d-none:not(:visible):contains(integer)",
        },
        {
            content: "Count of matching lines",
            trigger: ".o_field_x2many .mbt_line_search_count:contains(/)",
        },
        {
            content: "Clear the search",
            trigger: ".o_field_x2many .mbt_line_search_clear",
            run: "click",
        },
        {
            content: "Every line is back",
            trigger: ".o_field_x2many:not(:has(.o_data_row.d-none)) .o_data_row:contains(integer)",
        },
    ],
});

// Top bar: bookmarks, language menu and a hidden user menu link.
// Started on the list of models, with a "Contacts" bookmark and French active.
registry.category("web_tour.tours").add("advanced_backend_theme_topbar_tour", {
    steps: () => [
        // Branding switch: Help is hidden from the user menu
        {
            content: "Open the user menu",
            trigger: ".o_user_menu",
            run: "click",
        },
        {
            content: "Help is hidden",
            trigger: ".o-dropdown--menu:has([data-menu=preferences]) [data-menu=support]:not(:visible)",
        },
        {
            content: "Close the user menu",
            trigger: ".o_user_menu",
            run: "click",
        },
        // Bookmarks
        {
            content: "The models list is shown",
            trigger: ".o_list_view .o_data_row",
        },
        {
            content: "Open the bookmarks",
            trigger: ".mbt_bookmarks_toggle",
            run: "click",
        },
        {
            content: "Bookmark this page",
            trigger: ".mbt_bookmarks_menu .mbt_bookmark_add",
            run: "click",
        },
        {
            content: "Name it",
            trigger: ".mbt_bookmarks_menu .mbt_bookmark_name_input",
            run: "edit Model list",
        },
        {
            content: "Save the name",
            trigger: ".mbt_bookmarks_menu .mbt_bookmark_name_input",
            run: "press Enter",
        },
        {
            content: "The page is now bookmarked",
            trigger: ".mbt_bookmarks_menu .mbt_bookmark_active .mbt_bookmark_link:contains(Model list)",
        },
        {
            content: "Open the Contacts bookmark",
            trigger: ".mbt_bookmarks_menu .mbt_bookmark_link:contains(Contacts)",
            run: "click",
        },
        {
            content: "The contacts open, and the menu closes",
            trigger: "body:not(:has(.mbt_bookmarks_menu)) .o_breadcrumb:not(:contains(Models)) .active",
        },
        {
            content: "Open the bookmarks again",
            trigger: ".mbt_bookmarks_toggle",
            run: "click",
        },
        {
            content: "Remove this page from the bookmarks",
            trigger: ".mbt_bookmarks_menu .mbt_bookmark_current_remove",
            run: "click",
        },
        {
            content: "Only the models list is left",
            trigger: ".mbt_bookmarks_menu:not(:has(.mbt_bookmark_link:contains(Contacts))) .mbt_bookmark_link:contains(Model list)",
        },
        {
            content: "Close the bookmarks",
            trigger: ".mbt_bookmarks_toggle",
            run: "click",
        },
        // Language
        {
            content: "Open the language menu",
            trigger: ".mbt_language_toggle:contains(EN)",
            run: "click",
        },
        {
            content: "Switch to French",
            trigger: ".mbt_language_menu .mbt_language_item[data-lang=fr_FR]",
            run: "click",
            expectUnloadPage: true,
        },
        {
            content: "The page reloads in French",
            trigger: ".mbt_language_toggle:contains(FR)",
        },
    ],
});
