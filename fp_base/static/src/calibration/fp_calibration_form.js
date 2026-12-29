import { registry } from "@web/core/registry";
import { formView } from "@web/views/form/form_view";

/**
 * Saving a new passed calibration asks what to do with the NCR and CAPA the
 * earlier failure left open.
 */
export class FpCalibrationFormController extends formView.Controller {
    async onWillSaveRecord(record) {
        this.fpIsNewCalibration = record.isNew;
        return super.onWillSaveRecord(...arguments);
    }

    async onRecordSaved(record) {
        await super.onRecordSaved(...arguments);
        const isNew = this.fpIsNewCalibration;
        this.fpIsNewCalibration = false;
        // The "Review NCR / CAPA" button saves first and opens the wizard itself.
        if (!isNew || this.fpFromReviewButton) {
            return;
        }
        const action = await this.orm.call(record.resModel, "action_fp_review_records", [
            [record.resId],
        ]);
        if (action) {
            await this.actionService.doAction(action, { onClose: () => this.model.load() });
        }
    }

    async beforeExecuteActionButton(clickParams) {
        this.fpFromReviewButton = clickParams.name === "action_fp_review_records";
        try {
            return await super.beforeExecuteActionButton(...arguments);
        } finally {
            this.fpFromReviewButton = false;
        }
    }
}

registry.category("views").add("fp_calibration_form", {
    ...formView,
    Controller: FpCalibrationFormController,
});
