import { patch } from "@web/core/utils/patch";
import { registry } from "@web/core/registry";
import { user } from "@web/core/user";
import { UserMenu } from "@web/webclient/user_menu/user_menu";
import { ImStatusDropdown } from "@mail/core/common/im_status_dropdown";
import { _t } from "@web/core/l10n/translation";

// Icons drawn next to Odoo's own user menu items (inline SVG: Odoo's icon
// font is a subset and may not have them). Items other apps add keep no icon.
const ITEM_ICONS = {
    support: "help",
    share_url: "share",
    shortcuts: "keyboard",
    preferences: "person",
    install_pwa: "install",
    mysubscription_user_menu: "card",
    logout: "logout",
};

/**
 * User menu (avatar, top right): a header card with the user's picture, name,
 * login and database, icons before the items, and Log out in red.
 */
patch(UserMenu.prototype, {
    setup() {
        super.setup();
        this.mbtLogin = user.login;
    },
    mbtIcon(element) {
        return ITEM_ICONS[element.id] || "";
    },
});

/**
 * Presence as a row of chips (Online, Away, Busy, Offline) in place of Odoo's
 * "Online >" sub-menu: one click instead of two.
 */
export class MbtImStatusChips extends ImStatusDropdown {
    static template = "advanced_backend_theme.ImStatusChips";

    get mbtStatuses() {
        return [
            { code: "online", label: _t("Online") },
            { code: "away", label: _t("Away") },
            { code: "busy", label: _t("Busy"), title: _t("Do Not Disturb: you will not receive any notifications") },
            { code: "offline", label: _t("Offline") },
        ];
    }

    get mbtCurrent() {
        return this.store.self_user?.imStatusUI || "offline";
    }
}

registry.category("user_menuitems").add(
    "im_status",
    () => ({ type: "component", contentComponent: MbtImStatusChips, sequence: 45 }),
    { force: true }
);
