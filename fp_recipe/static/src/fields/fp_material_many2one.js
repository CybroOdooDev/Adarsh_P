/** @odoo-module **/
// Material picker for recipe ingredient lines. When the material's product form is
// saved from the internal-link dialog, reload the recipe version (keeping unsaved
// edits) so its allergen roll-up shows the product's current allergens.
import { registry } from "@web/core/registry";
import { Many2OneField } from "@web/views/fields/many2one/many2one_field";

export class FpMaterialMany2One extends Many2OneField {
    get m2oProps() {
        const props = super.m2oProps;
        const record = this.props.record;
        return {
            ...props,
            onRecordSaved: async () => {
                await props.onRecordSaved();
                // The ingredient row's parent record is the recipe version form.
                const version = record._parentRecord;
                if (version && typeof version.safeLoad === "function" && version.resId) {
                    await version.safeLoad();
                }
            },
        };
    }
}

registry.category("fields").add("fp_material_many2one", {
    ...registry.category("fields").get("many2one"),
    component: FpMaterialMany2One,
});

