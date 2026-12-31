import { Component } from "@odoo/owl";
import { browser } from "@web/core/browser/browser";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { user } from "@web/core/user";
import { useService } from "@web/core/utils/hooks";

/**
 * Top bar button that switches the current user between light and dark.
 * The choice is saved on the user (res.users.mbt_color_scheme) and the page
 * reloads, because the server picks the light or dark stylesheet.
 */
export class ColorSchemeToggle extends Component {
    static template = "advanced_backend_theme.ColorSchemeToggle";

    setup() {
        this.orm = useService("orm");
    }

    get isDark() {
        return document.documentElement.dataset.theme === "dark";
    }

    get label() {
        return this.isDark ? _t("Switch to light mode") : _t("Switch to dark mode");
    }

    async toggle() {
        await this.orm.write("res.users", [user.userId], {
            mbt_color_scheme: this.isDark ? "light" : "dark",
        });
        browser.location.reload();
    }
}

registry.category("systray").add(
    "advanced_backend_theme.color_scheme_toggle",
    { Component: ColorSchemeToggle },
    { sequence: 30 }
);
