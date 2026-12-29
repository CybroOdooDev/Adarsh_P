import { ConfirmationDialog } from "@web/core/confirmation_dialog/confirmation_dialog";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { CalendarController } from "@web/views/calendar/calendar_controller";
import { calendarView } from "@web/views/calendar/calendar_view";

export class ShiftRosterCalendarController extends CalendarController {
    static template = "fp_planning.ShiftRosterCalendarController";

    setup() {
        super.setup();
        this.notification = useService("notification");
    }

    onClickAddShift() {
        this.action.doAction("fp_planning.fp_add_shift_wizard_action", {
            onClose: () => this.model.load(),
        });
    }

    async onClickPublish() {
        const dateFrom = this.model.rangeStart.toISODate();
        const dateTo = this.model.rangeEnd.toISODate();
        const count = await this.orm.searchCount("fp.shift.roster", [
            ["date", ">=", dateFrom],
            ["date", "<=", dateTo],
            ["state", "=", "draft"],
        ]);
        if (!count) {
            this.notification.add(
                _t("No Draft shifts found between %(from)s and %(to)s.", {
                    from: dateFrom,
                    to: dateTo,
                }),
                { type: "warning" }
            );
            return;
        }
        this.displayDialog(ConfirmationDialog, {
            title: _t("Publish Shifts"),
            body: _t(
                "Publish %(count)s Draft shift(s) from %(from)s to %(to)s?",
                { count, from: dateFrom, to: dateTo }
            ),
            confirmLabel: _t("Publish"),
            confirm: async () => {
                const published = await this.orm.call(
                    "fp.shift.roster",
                    "action_publish_range",
                    [dateFrom, dateTo]
                );
                this.notification.add(
                    _t("%(count)s shift(s) published.", { count: published }),
                    { type: "success" }
                );
                await this.model.load();
            },
            cancel: () => {},
        });
    }

    onClickCopyPreviousWeek() {
        this.action.doAction("fp_planning.fp_copy_roster_wizard_action", {
            onClose: () => this.model.load(),
        });
    }
}

export const shiftRosterCalendarView = {
    ...calendarView,
    Controller: ShiftRosterCalendarController,
};

registry.category("views").add("fp_shift_roster_calendar", shiftRosterCalendarView);
