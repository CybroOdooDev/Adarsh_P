/** @odoo-module **/
import { onWillUnmount, useSubEnv } from "@odoo/owl";
import { patch } from "@web/core/utils/patch";
import { X2ManyField } from "@web/views/fields/x2many/x2many_field";
import { FormController } from "@web/views/form/form_controller";

patch(X2ManyField.prototype, {
    setup() {
        super.setup(...arguments);
        if (this.props.record?.resModel === "fp.recipe" && this.props.name === "version_ids") {
            let unmounted = false;
            onWillUnmount(() => {
                unmounted = true;
            });
            useSubEnv({
                fpSaveParentRecipe: async () => {
                    if (unmounted || !this.props.record) {
                        return;
                    }
                    if (await this.props.record.isDirty()) {
                        if (!unmounted) {
                            await this.props.record.save();
                        }
                    }
                },
            });
        }
        if (
            this.props.record?.resModel === "fp.recipe.version" &&
            this.props.name === "substitute_ids" &&
            typeof this._openRecord === "function"
        ) {
            let unmounted = false;
            onWillUnmount(() => {
                unmounted = true;
            });
            const origOpenRecord = this._openRecord;
            this._openRecord = (params) => {
                const origOnClose = params?.onClose;
                return origOpenRecord({
                    ...params,
                    onClose: (...args) => {
                        origOnClose?.(...args);
                        const version = this.props.record;
                        setTimeout(() => {
                            if (
                                !unmounted &&
                                version &&
                                version.resId &&
                                typeof version.safeLoad === "function"
                            ) {
                                version.safeLoad();
                            }
                        }, 0);
                    },
                });
            };
        }
    },
});

patch(FormController.prototype, {
    async save(params) {
        const saved = await super.save(...arguments);
        if (
            saved &&
            this.model.root.resModel === "fp.recipe.version" &&
            this.env.inDialog &&
            this.env.fpSaveParentRecipe
        ) {
            const saveParent = this.env.fpSaveParentRecipe;
            setTimeout(() => {
                saveParent();
            }, 0);
        }
        return saved;
    },

    async beforeExecuteActionButton(clickParams) {
        if (
            this.model.root.resModel === "fp.recipe.substitute" &&
            !this.model.root.resId &&
            clickParams.name === "action_approve" &&
            clickParams.type === "object"
        ) {
            await this.model.root.update({ approve_on_create: true });
            return false;
        }
        return super.beforeExecuteActionButton(...arguments);
    },
});

