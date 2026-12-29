import { patch } from "@web/core/utils/patch";
import { WebClient } from "@web/webclient/webclient";
import { openHomeMenu } from "../home_menu/home_menu_bus";
import { FpSidebar } from "../sidebar/sidebar";

/** The app of a module: its own one, else the one it has the most menus in. */
function appOfModule(menuService, module) {
    const isOfModule = (menu) => menu.xmlid?.startsWith(`${module}.`);
    const apps = menuService.getApps();
    const count = (app) =>
        menuService.getAll().filter((m) => m.appID === app.id && isOfModule(m)).length;
    return (
        apps.find(isOfModule) ||
        // the sort is stable: of two equal apps, the first one stays first
        apps.filter(count).sort((a, b) => count(b) - count(a))[0]
    );
}

// rendered by the extension of web.WebClient in theme/sidebar/sidebar.xml
WebClient.components = { ...WebClient.components, FpSidebar };

patch(WebClient.prototype, {
    async loadRouterState() {
        await super.loadRouterState(...arguments);
        await this._setFpAppOfAction();
    },

    /**
     * A link opened in a new tab (the order in the notification of a replenishment,
     * the button of an email) can lead to a page that no menu opens. Web then knows
     * no app and leaves the navbar empty: take the app of the module of the action,
     * else the one of the model.
     */
    async _setFpAppOfAction() {
        const action = this.actionService.currentController?.action;
        if (!action || this.menuService.getCurrentApp()) {
            return;
        }
        const module = action.xml_id?.split(".")[0];
        // base has actions of every kind: its apps (Settings, Apps) tell nothing
        let app = module && module !== "base" && appOfModule(this.menuService, module);
        if (!app && action.res_model) {
            const appId = await this.env.services.orm.silent
                .call("ir.ui.menu", "fp_app_of_model", [action.res_model])
                .catch(() => false);
            app = this.menuService.getApps().find((a) => a.id === appId);
        }
        // the user may have opened an app in the meantime
        if (app && !this.menuService.getCurrentApp()) {
            this.menuService.setCurrentMenu(app);
        }
    },

    /** With no action to restore (e.g. right after login), show the home menu. */
    _loadDefaultApp() {
        openHomeMenu(this.env);
    },
});
