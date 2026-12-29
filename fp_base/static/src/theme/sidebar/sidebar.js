import { Component, onMounted, onPatched, onWillUnmount, useState } from "@odoo/owl";
import { useBus, useService } from "@web/core/utils/hooks";
import { computeAppsAndMenuItems } from "@web/webclient/menus/menu_helpers";
import { appIconUrl, appOrder, sortApps } from "../home_menu/home_menu";
import { toggleHomeMenu } from "../home_menu/home_menu_bus";

/**
 * Sidebar of the backend: a rail with the home button and the apps, the one on
 * screen marked. The menus of the app are in the navbar (theme/navbar).
 *
 * Small screens keep the burger menu of web: nothing is rendered there.
 */
export class FpSidebar extends Component {
    static template = "fp_base.Sidebar";

    setup() {
        this.menuService = useService("menu");
        this.ui = useService("ui");
        this.state = useState({ appId: null });
        this.appOrder = useState(appOrder); // rendered again when the user moves an app
        const update = () => this._update();
        useBus(this.env.bus, "ACTION_MANAGER:UI-UPDATED", update);
        useBus(this.env.bus, "MENUS:APP-CHANGED", update);
        update();
        onMounted(() => this._syncBody());
        onPatched(() => this._syncBody());
        onWillUnmount(() => document.body.classList.remove("o_fp_sidebar_on"));
    }

    /** Follow the app on screen. */
    _update() {
        const app = this.menuService.getCurrentApp();
        this.state.appId = app ? app.id : null;
    }

    /** The page makes room for the rail (see sidebar.scss). */
    _syncBody() {
        document.body.classList.toggle("o_fp_sidebar_on", !this.ui.isSmall);
    }

    get apps() {
        return sortApps(
            computeAppsAndMenuItems(this.menuService.getMenuAsTree("root")).apps,
            this.appOrder.keys
        );
    }

    appIcon(app) {
        return appIconUrl(app);
    }

    onAppClick(app, ev) {
        if (ev.ctrlKey || ev.metaKey || ev.shiftKey || ev.button === 1) {
            return; // let the browser open the href in a new tab or window
        }
        ev.preventDefault();
        this.menuService.selectMenu(this.menuService.getMenu(app.id));
    }

    /**
     * The page is wider or narrower now: status bars, stat buttons and list
     * columns only fit themselves again when the window says so.
     */
    onTransitionEnd(ev) {
        if (ev.target === ev.currentTarget && ev.propertyName === "width") {
            window.dispatchEvent(new Event("resize"));
        }
    }

    onHome() {
        toggleHomeMenu(this.env);
    }
}
