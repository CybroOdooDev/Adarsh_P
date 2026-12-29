import { registry } from "@web/core/registry";

registry.category("web_tour.tours").add("fp_product_form_tour", {
    steps: () => [
        {
            content: "Products list opens",
            trigger: ".o_list_view, .o_kanban_view, .o_form_view",
        },
        {
            content: "Create a product",
            trigger: ".o-kanban-button-new, .o_list_button_add",
            run: "click",
        },
        {
            content: "The Food tab is there",
            trigger: ".o_notebook .nav-link:contains('Food')",
        },
        {
            content: "Nutrition and Specification tabs show for food products",
            trigger: ".o_notebook .nav-link:contains('Nutrition')",
        },
        {
            content: "Open the Nutrition tab",
            trigger: ".o_notebook .nav-link:contains('Nutrition')",
            run: "click",
        },
        {
            content: "The nutrient list is shown",
            trigger: ".o_field_widget[name='fp_nutrient_ids']  th:contains('Nutrient')",
        },
        {
            content: "Open the Specification tab",
            trigger: ".o_notebook .nav-link:contains('Specification')",
            run: "click",
        },
        {
            content: "The specification editor is shown",
            trigger: ".o_field_widget[name='fp_specification'] .odoo-editor-editable, .o_field_widget[name='fp_specification'] .o_readonly",
        },
    ],
});
