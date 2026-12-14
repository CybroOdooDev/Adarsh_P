import { Component, proxy, useEffect, usePlugin } from "@odoo/owl";
import { DebugModePlugin } from "@web/core/debug_mode_plugin";
import { registry } from "@web/core/registry";
import { useBus, useService } from "@web/core/utils/hooks";
import { ThemePlugin } from "../theme/theme_plugin";

// Menu positions that replace Odoo's apps dropdown.
// Remembers whether the current app's menus are folded in the sidebar.
const SECTIONS_COLLAPSED_KEY = "advanced_backend_theme.sidebar_sections_collapsed";
const RAIL_LAYOUTS = ["sidebar", "icon_bar", "icon_panel"];

/**
 * Apps menu for every menu position but "Top menu":
 * - sidebar: apps with their names, the current app's menus below it;
 * - icon_bar: app icons only;
 * - icon_panel: app icons, and the current app's menus in a panel beside them;
 * - apps_bar: app icons in a row above the top bar.
 *
 * Registered as a main component (rendered by both the Community and the
 * Enterprise web client) so no core component has to be patched. The menu
 * position comes from the theme plugin, so the theme drawer previews it live.
 */
export class AppSidebar extends Component {
    static template = "advanced_backend_theme.AppSidebar";

    setup() {
        this.menuService = useService("menu");
        this.ui = proxy(useService("ui"));
        this.debugMode = usePlugin(DebugModePlugin);
        this.themePlugin = usePlugin(ThemePlugin);
        this.state = proxy({
            fullscreen: false,
            sectionsCollapsed: localStorage.getItem(SECTIONS_COLLAPSED_KEY) === "1",
        });
        useBus(this.env.bus, "ACTION_MANAGER:UI-UPDATED", ({ detail: mode }) => {
            if (mode !== "new") {
                this.state.fullscreen = mode === "fullscreen";
            }
        });
        // Opening another app shows its menus, even if the previous app's were folded.
        let lastAppId = this.currentApp?.id;
        useBus(this.env.bus, "MENUS:APP-CHANGED", () => {
            const appId = this.currentApp?.id;
            if (appId !== lastAppId) {
                if (lastAppId !== undefined && appId !== undefined) {
                    this.setSectionsCollapsed(false);
                }
                lastAppId = appId;
            }
        });
        // Let the stylesheet drop the space kept for the menu when it is not shown.
        useEffect(() => {
            document.body.classList.toggle("mbt_sidebar_hidden", !this.isVisible);
            document.body.classList.toggle("mbt_panel_hidden", this.isVisible && !this.hasPanel);
        });
    }

    get layout() {
        return this.themePlugin.state.values.layout;
    }

    get branding() {
        return this.themePlugin.state.branding;
    }

    get isVisible() {
        return (
            (RAIL_LAYOUTS.includes(this.layout) || this.layout === "apps_bar") &&
            !this.ui.isSmall &&
            !this.state.fullscreen
        );
    }

    get isRail() {
        return RAIL_LAYOUTS.includes(this.layout);
    }

    get isWide() {
        return this.layout === "sidebar";
    }

    /** The panel beside the icons, only when the current app has menus to list. */
    get hasPanel() {
        return this.layout === "icon_panel" && this.currentAppSections.length > 0;
    }

    get apps() {
        return this.menuService.getApps();
    }

    get currentApp() {
        return this.menuService.getCurrentApp();
    }

    get currentAppSections() {
        const app = this.currentApp;
        return app ? this.menuService.getMenuAsTree(app.id).childrenTree : [];
    }

    get brandInitial() {
        return (this.branding.brand_name || "").trim().charAt(0).toUpperCase();
    }

    appIcon(app) {
        if (app.webIconData) {
            return { image: app.webIconData };
        }
        if (app.webIcon) {
            const [iconClass, color, background] = app.webIcon.split(",");
            return { iconClass, color, background };
        }
        return { letter: app.name.charAt(0) };
    }

    href(menu) {
        const url = `/odoo/${menu.actionPath || "action-" + menu.actionID}`;
        const mode = this.debugMode.toString();
        return mode ? `${url}?debug=${mode}` : url;
    }

    /** Fold or unfold the current app's menus below it (sidebar position). */
    toggleSections() {
        this.setSectionsCollapsed(!this.state.sectionsCollapsed);
    }

    setSectionsCollapsed(collapsed) {
        this.state.sectionsCollapsed = collapsed;
        localStorage.setItem(SECTIONS_COLLAPSED_KEY, collapsed ? "1" : "0");
    }

    select(menu) {
        this.menuService.selectMenu(menu);
    }
}

registry.category("main_components").add("advanced_backend_theme.AppSidebar", {
    Component: AppSidebar,
});
