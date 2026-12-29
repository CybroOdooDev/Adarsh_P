import { registry } from "@web/core/registry";
import { SelectionField, selectionField } from "@web/views/fields/selection/selection_field";

const TOLERANCE_RESULTS = new Set(["within_tolerance", "out_of_tolerance"]);
const DETECTION_RESULTS = new Set(["detected_rejected", "detected_not_rejected", "not_detected"]);

export class DetectorActualResultField extends SelectionField {
    get options() {
        const allOptions = super.options;
        const expected = this.props.record.data.expected_result;
        if (expected === "within_tolerance") {
            return allOptions.filter(([value]) => TOLERANCE_RESULTS.has(value));
        }
        if (expected === "detect_reject" || expected === "alarm_stop") {
            return allOptions.filter(([value]) => DETECTION_RESULTS.has(value));
        }
        return allOptions;
    }
}

export const detectorActualResultField = {
    ...selectionField,
    component: DetectorActualResultField,
};

registry.category("fields").add("detector_actual_result", detectorActualResultField);

