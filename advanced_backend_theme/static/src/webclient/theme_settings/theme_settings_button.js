import { Component, usePlugin } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { user } from "@web/core/user";
import { ThemePlugin } from "../theme/theme_plugin";

/** Top bar button (administrators only) that opens the theme drawer. */
export class ThemeSettingsButton extends Component {
    static template = "advanced_backend_theme.ThemeSettingsButton";

    setup() {
        this.theme = usePlugin(ThemePlugin);
    }
}

registry.category("systray").add(
    "advanced_backend_theme.theme_settings",
    { Component: ThemeSettingsButton, isDisplayed: () => user.isSystem },
    { sequence: 25 }
);
