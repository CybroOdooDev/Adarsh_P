import {
    Component,
    onMounted,
    onPatched,
    onWillRender,
    onWillUnmount,
    reactive,
    useExternalListener,
    useRef,
    useState,
} from "@odoo/owl";
import { browser } from "@web/core/browser/browser";
import { router } from "@web/core/browser/router";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { user } from "@web/core/user";
import { useBus, useService } from "@web/core/utils/hooks";
import { fuzzyLookup } from "@web/core/utils/search";
import { useSortable } from "@web/core/utils/sortable_owl";
import { computeAppsAndMenuItems } from "@web/webclient/menus/menu_helpers";
import { HOME_MENU_EVENT, homeMenuRequest } from "./home_menu_bus";

const ICON_PATH = "/fp_base/static/src/img/modules/";

/** Width of one app cell in px; keep in step with $fp-cell in the scss. */
const CELL_WIDTH = 112;
/** Rows of apps on a page. */
const ROWS = 3;
/** A press that moves the pointer further than this is a swipe, not a click. */
const DRAG_THRESHOLD = 6;
/** Share of the page width a swipe must cover to turn the page. */
const SWIPE_TURN = 0.12;
/** Wheel turns at most one page in this time, in ms. */
const WHEEL_COOLDOWN = 450;
/** An app held this close to the side of the pages, or past it, turns the page (px). */
const TURN_EDGE = 8;
/** Time an app is held there before the page turns, in ms. */
const TURN_DELAY = 600;

/**
 * Icons of the "Cocoa and tangerine" set shown in the home menu instead of the
 * icon of the menu, keyed by app menu xmlid.
 */
const APP_ICONS = {
    "fp_base.menu_fp_root": "fp_base_2_database.svg",
    "fp_recipe.menu_fp_recipe_app_root": "fp_recipe.svg",
    "fp_safety.menu_fp_safety_root": "fp_safety.svg",
    "fp_coldchain.menu_fp_coldchain_root": "fp_coldchain.svg",
    "fp_procurement.menu_fp_procurement_root": "fp_procurement.svg",
    "fp_production.menu_fp_production_root": "fp_production.svg",
    "fp_shopfloor.menu_fp_shopfloor_root": "fp_shopfloor.svg",
    "fp_batchrecord.menu_fp_batchrecord_root": "fp_batchrecord.svg",
    "fp_planning.menu_fp_planning_root": "fp_planning.svg",
    "fp_traceability.menu_fp_traceability_root": "fp_traceability.svg",
    "fp_costing.menu_fp_costing_root": "fp_costing.svg",
};

/** Image of an app: the one of the suite when there is one, else its own. */
export function appIconUrl(app) {
    const icon = APP_ICONS[app.xmlid];
    return icon ? ICON_PATH + icon : app.webIconData;
}

/** Order the user gave to the apps, shared by the home menu and the sidebar. */
export const appOrder = reactive({ keys: user.settings.fp_home_menu_order || [] });

/** A menu made by hand has no xmlid. */
function appKey(app) {
    return app.xmlid || `menu_${app.id}`;
}

/** The apps in the order of the user; those not placed yet (new apps) come last. */
export function sortApps(apps, order) {
    const rank = new Map(order.map((key, index) => [key, index]));
    const rankOf = (app) => rank.get(appKey(app)) ?? rank.size;
    return [...apps].sort((a, b) => rankOf(a) - rankOf(b));
}

/** Show the apps in this order and keep it in the settings of the user. */
async function saveAppOrder(apps) {
    const before = appOrder.keys;
    const shown = apps.map(appKey);
    // apps not loaded now (rights, company) stay known
    const keys = [...shown, ...before.filter((key) => !shown.includes(key))];
    appOrder.keys = keys;
    try {
        await user.setUserSettings("fp_home_menu_order", keys);
    } catch (error) {
        appOrder.keys = before;
        throw error;
    }
}

/**
 * Stations of the drawing behind the home menu
 * (static/src/img/theme/plant_backdrop.svg): the gate, then one wide S line, procurement down to
 * dispatch, ending at the truck. `x` and `y` place the label next to its
 * machine, in % of the drawing. A zone opens the first menu of `xmlids` found in the loaded
 * menus; when none is found it is shown faded.
 */
const STATIONS = [
    {
        key: "gate",
        label: _t("Gate Entry"),
        x: 5.4,
        y: 23.3,
        xmlids: ["fp_procurement.menu_gate_entry"],
    },
    {
        key: "procurement",
        label: _t("Procurement"),
        x: 15.4,
        y: 23.8,
        xmlids: ["fp_procurement.menu_fp_procurement", "purchase.menu_purchase_root"],
    },
    {
        key: "quality",
        label: _t("Quality"),
        x: 22.5,
        y: 24.3,
        xmlids: ["fp_base.menu_fp_quality_check", "fp_base.menu_fp_quality"],
    },
    {
        key: "recipe",
        label: _t("Recipe"),
        x: 82.1,
        y: 28.6,
        xmlids: ["fp_recipe.menu_fp_recipes_top", "fp_recipe.menu_fp_recipe_app_root"],
    },
    {
        key: "production",
        label: _t("Production"),
        x: 85.8,
        y: 80.0,
        xmlids: ["fp_production.menu_fp_production_root", "fp_production.menu_fp_production", "mrp.menu_mrp_root"],
    },
    {
        key: "packing",
        label: _t("Packing"),
        x: 76.3,
        y: 80.7,
        xmlids: ["fp_production.menu_fp_packing", "fp_traceability.menu_fp_traceability_root", "mrp.menu_mrp_root"],
    },
    {
        key: "dispatch",
        label: _t("Dispatch"),
        x: 18.9,
        y: 84.8,
        xmlids: ["stock.menu_stock_root"],
    },
];

/**
 * Apps in pages of three rows. A page is turned by swiping it with the mouse
 * (it follows the pointer, then snaps), with the wheel or a touchpad, or with
 * the left and right arrows. There are no page buttons.
 *
 * An app is moved by the grip in its corner, never by the app itself: a press on
 * the app opens it or swipes the page. The order is kept per user.
 */
export class FpHomeMenu extends Component {
    static template = "fp_base.HomeMenu";

    setup() {
        this.searchInput = useRef("searchInput");
        this.pagesEl = useRef("pagesEl");
        this.menuService = useService("menu");
        this.actionService = useService("action");
        this.titleService = useService("title");
        this.stations = STATIONS;
        this.state = useState({
            open: false,
            query: "",
            focusedIndex: 0,
            areaWidth: 0,
            page: 0,
        });
        this.appOrder = useState(appOrder); // rendered again when the user moves an app
        // Read many times per render, scroll and key: kept until the next render.
        this._menus = null;
        onWillRender(() => {
            this._menus = null;
        });
        this._drag = null;
        this._wheelAt = 0;
        this.sortable = useSortable({
            ref: this.pagesEl,
            elements: ".o_fp_app",
            handle: ".o_fp_app_grip",
            groups: ".o_fp_page",
            connectGroups: true,
            placeholderClasses: ["o_fp_app_placeholder"],
            cursor: "grabbing",
            tolerance: 4,
            touchDelay: 0,
            // the pages snap: they are turned, not scrolled
            edgeScrolling: { enabled: false },
            onDragStart: () => this._onAppDragStart(),
            onDragEnd: () => this._onAppDragEnd(),
            onDrop: (params) => this._onAppDrop(params),
        });
        if (homeMenuRequest.pending) {
            this._open();
        }

        useBus(this.env.bus, HOME_MENU_EVENT, ({ detail }) => {
            if (detail.mode === "open") {
                this._open();
            } else if (detail.mode === "close") {
                this._close();
            } else if (this.state.open) {
                // after a refresh there may be no page underneath
                if (this.canClose) {
                    this._close();
                }
            } else {
                this._open();
            }
        });
        // Any action shown while the home menu is open (systray, notification,
        // link...) takes the screen: close the home menu.
        useBus(this.env.bus, "ACTION_MANAGER:UI-UPDATED", () => {
            if (this.state.open && !this._selecting) {
                this._close();
            }
        });
        // before the shortcuts of the page underneath, which would take the key
        useExternalListener(window, "keydown", (ev) => this._onWindowEscape(ev), { capture: true });
        useExternalListener(window, "keydown", (ev) => this._onWindowKeydown(ev));
        useExternalListener(window, "resize", () => this._measure());
        useExternalListener(window, "pointerdown", (ev) => this._onWindowPointerDown(ev));
        useExternalListener(window, "pointermove", (ev) => this._onPointerMove(ev));
        useExternalListener(window, "pointerup", (ev) => this._onPointerUp(ev));
        // the pages exist only once rendered: measure them after each render
        onMounted(() => this._measure());
        onPatched(() => this._measure());
        onWillUnmount(() => {
            this._stopTurning();
            document.body.classList.remove("o_fp_home_open");
        });
    }

    // ------------------------------------------------------------------
    // Apps and pages
    // ------------------------------------------------------------------

    _appsAndItems() {
        this._menus ??= computeAppsAndMenuItems(this.menuService.getMenuAsTree("root"));
        return this._menus;
    }

    _apps() {
        return sortApps(this._appsAndItems().apps, this.appOrder.keys);
    }

    /** Columns that fit the width of the page, between 3 and 7. */
    get columns() {
        const width = this.state.areaWidth || 900;
        return Math.max(3, Math.min(7, Math.floor(width / CELL_WIDTH)));
    }

    get pages() {
        const size = this.columns * ROWS;
        const apps = this._apps();
        const pages = [];
        for (let start = 0; start < apps.length; start += size) {
            pages.push(apps.slice(start, start + size));
        }
        return pages.length ? pages : [[]];
    }

    get currentPage() {
        return Math.min(this.state.page, this.pages.length - 1);
    }

    /** Staggered entry of the tiles, capped so long pages do not wait. */
    appDelay(index) {
        return Math.min(index, 21) * 16;
    }

    /** Icon of the theme set for Food Processing apps, else the menu icon. */
    appIcon(app) {
        return appIconUrl(app);
    }

    /** Apps then menu entries matching the query, used while searching. */
    get results() {
        const query = this.state.query.trim();
        if (!query) {
            return [];
        }
        const { apps, menuItems } = this._appsAndItems();
        const foundApps = fuzzyLookup(query, apps, (app) => app.label).map((app) => ({
            ...app,
            isApp: true,
        }));
        const foundItems = fuzzyLookup(query, menuItems, (item) =>
            (item.parents + " / " + item.label).split("/").reverse().join("/")
        );
        return [...foundApps, ...foundItems];
    }

    get canClose() {
        return Boolean(this.actionService.currentController);
    }

    // ------------------------------------------------------------------
    // Turning pages
    // ------------------------------------------------------------------

    goToPage(page, smooth = true) {
        const el = this.pagesEl.el;
        page = Math.max(0, Math.min(page, this.pages.length - 1));
        if (el) {
            el.scrollTo({ left: page * el.clientWidth, behavior: smooth ? "smooth" : "instant" });
        }
        if (page !== this.state.page) {
            this.state.page = page;
        }
    }

    onPagesScroll() {
        const el = this.pagesEl.el;
        if (!el || this._drag) {
            return;
        }
        const page = Math.round(el.scrollLeft / Math.max(el.clientWidth, 1));
        if (page !== this.state.page) {
            this.state.page = page;
        }
    }

    /** A vertical wheel turns one page; a horizontal one (touchpad) scrolls natively. */
    onPagesWheel(ev) {
        if (Math.abs(ev.deltaX) > Math.abs(ev.deltaY) || this.pages.length < 2) {
            return;
        }
        ev.preventDefault();
        const now = Date.now();
        if (Math.abs(ev.deltaY) < 4 || now - this._wheelAt < WHEEL_COOLDOWN) {
            return;
        }
        this._wheelAt = now;
        this.goToPage(this.currentPage + (ev.deltaY > 0 ? 1 : -1));
    }

    onPointerDown(ev) {
        const el = this.pagesEl.el;
        if (ev.button !== 0 || ev.pointerType === "touch" || !el || this.pages.length < 2) {
            return; // touch screens swipe natively
        }
        if (ev.target.closest(".o_fp_app_grip")) {
            return; // moves the app, not the page
        }
        this._drag = { startX: ev.clientX, startLeft: el.scrollLeft, moved: false, page: this.currentPage };
    }

    _onPointerMove(ev) {
        if (this.sortable.dragging) {
            this._turnAtEdge(ev.clientX);
            return;
        }
        const drag = this._drag;
        const el = this.pagesEl.el;
        if (!drag || !el) {
            return;
        }
        const dx = ev.clientX - drag.startX;
        if (!drag.moved && Math.abs(dx) > DRAG_THRESHOLD) {
            drag.moved = true;
            el.classList.add("o_fp_pages_dragging");
        }
        if (drag.moved) {
            // the page follows the pointer, with resistance past the first and last page
            const max = el.scrollWidth - el.clientWidth;
            let left = drag.startLeft - dx;
            if (left < 0) {
                left = left / 3;
            } else if (left > max) {
                left = max + (left - max) / 3;
            }
            el.scrollLeft = left;
        }
    }

    _onPointerUp(ev) {
        const drag = this._drag;
        const el = this.pagesEl.el;
        if (!drag) {
            return;
        }
        this._drag = null;
        // the click that ends a swipe must not open an app
        this._suppressClick = drag.moved;
        browser.setTimeout(() => (this._suppressClick = false), 0);
        if (!drag.moved || !el) {
            return;
        }
        const dx = ev.clientX - drag.startX;
        let page = drag.page;
        if (Math.abs(dx) > el.clientWidth * SWIPE_TURN) {
            page += dx < 0 ? 1 : -1;
        }
        // snapping stays off until the page has settled, or it would jump
        this.goToPage(page);
        browser.setTimeout(() => el.classList.remove("o_fp_pages_dragging"), 450);
    }

    // ------------------------------------------------------------------
    // Moving apps
    // ------------------------------------------------------------------

    _onAppDragStart() {
        const el = this.pagesEl.el;
        // the height stays while an app comes to a full page, and the apps that
        // make room do not play their entry again
        el.style.height = `${el.offsetHeight}px`;
        el.classList.add("o_fp_pages_still", "o_fp_pages_arranging");
    }

    _onAppDragEnd() {
        this._stopTurning();
        const el = this.pagesEl.el;
        if (el) {
            el.style.height = "";
            el.classList.remove("o_fp_pages_arranging");
        }
    }

    /** An app held at the side of the pages turns them, one page at a time. */
    _turnAtEdge(x) {
        const el = this.pagesEl.el;
        if (!el) {
            return;
        }
        const { left, right } = el.getBoundingClientRect();
        const side = x < left + TURN_EDGE ? -1 : x > right - TURN_EDGE ? 1 : 0;
        if (side === this._turnSide) {
            return;
        }
        this._stopTurning();
        this._turnSide = side;
        if (side) {
            this._turnTimer = browser.setInterval(() => this._turnWithApp(side), TURN_DELAY);
        }
    }

    _turnWithApp(side) {
        const el = this.pagesEl.el;
        const page = this.currentPage + side;
        if (!el || page < 0 || page >= this.pages.length) {
            return;
        }
        this.goToPage(page);
        // dropped without going further, the app is on the page on screen
        el.children[page].append(el.querySelector(".o_fp_app_placeholder"));
    }

    _stopTurning() {
        browser.clearInterval(this._turnTimer);
        this._turnSide = 0;
    }

    /** The app takes the place it was dropped at, the ones after it move on. */
    _onAppDrop({ element, previous, next, parent }) {
        const placeholder = next ? next.previousElementSibling : previous.nextElementSibling;
        const places = [...parent.children].filter((el) => el !== element);
        const size = this.columns * ROWS;
        const place = Math.min(places.indexOf(placeholder), size - 1);
        const page = [...this.pagesEl.el.children].indexOf(parent);
        const apps = [...this._apps()];
        const from = apps.findIndex((app) => app.id === Number(element.dataset.menuId));
        const [app] = apps.splice(from, 1);
        apps.splice(page * size + place, 0, app);
        saveAppOrder(apps);
    }

    _measure() {
        const el = this.pagesEl.el;
        if (!el) {
            return;
        }
        const width = Math.round(el.clientWidth);
        // only write changes, so measuring after a render does not loop
        if (width && Math.abs(width - this.state.areaWidth) > 8) {
            this.state.areaWidth = width;
            this.goToPage(this.currentPage, false);
        }
    }

    // ------------------------------------------------------------------
    // Stations
    // ------------------------------------------------------------------

    /** First loaded menu of the station that leads to an action, or null. */
    _stationMenu(station) {
        const all = this.menuService.getAll();
        for (const xmlid of station.xmlids) {
            const menu = this._firstActionMenu(all.find((m) => m.xmlid === xmlid));
            if (menu) {
                return menu;
            }
        }
        return null;
    }

    /** The menu itself when it has an action, else its first descendant with one. */
    _firstActionMenu(menu) {
        if (!menu) {
            return null;
        }
        if (menu.actionID) {
            return menu;
        }
        for (const childId of menu.children || []) {
            const found = this._firstActionMenu(this.menuService.getMenu(childId));
            if (found) {
                return found;
            }
        }
        return null;
    }

    isStationAvailable(station) {
        return Boolean(this._stationMenu(station));
    }

    onStationClick(station) {
        const menu = this._stationMenu(station);
        if (menu) {
            this._selectMenu(menu);
        }
    }

    // ------------------------------------------------------------------
    // Handlers
    // ------------------------------------------------------------------

    onAppClick(app, ev) {
        if (this._suppressClick) {
            ev?.preventDefault();
            return;
        }
        if (ev && (ev.ctrlKey || ev.metaKey)) {
            return; // let the browser open the href in a new tab
        }
        ev?.preventDefault();
        this._selectMenu(this.menuService.getMenu(app.id));
    }

    onResultClick(result, ev) {
        if (ev && (ev.ctrlKey || ev.metaKey)) {
            return;
        }
        ev?.preventDefault();
        this._selectMenu(this.menuService.getMenu(result.id));
    }

    onSearchInput(ev) {
        this.state.query = ev.target.value;
        this.state.focusedIndex = 0;
        if (!this.state.query.trim()) {
            this.state.page = 0; // the pages are drawn again from the first one
        }
    }

    onSearchKeydown(ev) {
        const results = this.results;
        if (!results.length) {
            return;
        }
        if (ev.key === "ArrowDown") {
            ev.preventDefault();
            this.state.focusedIndex = (this.state.focusedIndex + 1) % results.length;
        } else if (ev.key === "ArrowUp") {
            ev.preventDefault();
            this.state.focusedIndex =
                (this.state.focusedIndex - 1 + results.length) % results.length;
        } else if (ev.key === "Enter") {
            ev.preventDefault();
            this.onResultClick(results[this.state.focusedIndex]);
        }
    }

    /** A press outside the search bar and its results ends the search: the apps are back. */
    _onWindowPointerDown(ev) {
        if (
            this.state.open &&
            this.state.query &&
            ev.button === 0 &&
            !ev.target.closest?.(".o_fp_gs_main, .o_fp_home_results")
        ) {
            this._resetSearch();
            this.state.page = 0;
        }
    }

    /** Escape ends the search, then closes the home page. */
    _onWindowEscape(ev) {
        // an app being moved goes back to its place, a menu or dialog above the
        // home page closes first
        if (
            this.sortable.dragging ||
            !this.state.open ||
            ev.key !== "Escape" ||
            document.querySelector(".modal, .o-dropdown--menu, .o_popover")
        ) {
            return;
        }
        ev.stopImmediatePropagation();
        if (this.state.query) {
            this._resetSearch();
        } else if (this.canClose) {
            this._close();
        }
    }

    _onWindowKeydown(ev) {
        if (!this.state.open) {
            return;
        }
        const target = ev.target;
        const inField = target.closest && target.closest("input, textarea, [contenteditable], .modal");
        // Left and right arrows turn the page when not searching.
        if ((ev.key === "ArrowRight" || ev.key === "ArrowLeft") && !this.state.query) {
            if (inField && target !== this.searchInput.el) {
                return;
            }
            ev.preventDefault();
            this.goToPage(this.currentPage + (ev.key === "ArrowRight" ? 1 : -1));
            return;
        }
        // Typing anywhere on the home menu goes to the search bar.
        const input = this.searchInput.el;
        const isPrintable = ev.key.length === 1 && !ev.ctrlKey && !ev.metaKey && !ev.altKey;
        if (input && isPrintable && document.activeElement !== input && !inField) {
            input.focus();
        }
    }

    // ------------------------------------------------------------------
    // Private
    // ------------------------------------------------------------------

    async _selectMenu(menu) {
        if (!menu) {
            return;
        }
        this._selecting = true;
        try {
            await this.menuService.selectMenu(menu);
        } finally {
            this._selecting = false;
        }
        this._close();
    }

    _open() {
        homeMenuRequest.pending = false;
        this._resetSearch();
        this.state.page = 0;
        this.state.open = true;
        document.body.classList.add("o_fp_home_open");
        this._enterRoute();
    }

    _close() {
        homeMenuRequest.pending = false;
        if (this.state.open) {
            this._leaveRoute();
        }
        this.state.open = false;
        this._resetSearch();
        this._drag = null;
        this._stopTurning();
        document.body.classList.remove("o_fp_home_open");
    }

    /** The address is the one of the home page: it names no page. */
    get _isHomeRoute() {
        const { action, model, resId, actionStack } = router.current;
        return !action && !model && !resId && !actionStack?.length;
    }

    /**
     * The home page covers the page it was opened from. It takes the address and
     * the title of the tab, so that a refresh shows the home page again.
     */
    _enterRoute() {
        this.titleService.setParts({ action: _t("Home") });
        if (this._isHomeRoute) {
            return;
        }
        // keep the search of the page in the browser history, for the back button
        const page = this.actionService.currentController;
        if (
            page?.getGlobalState &&
            ["action", "active_id", "resId"].every((key) => page.state?.[key] === router.current[key])
        ) {
            router.pushState({ globalState: page.getGlobalState() }, { sync: true });
        }
        router.pushState({}, { replace: true, sync: true });
    }

    /** Closed without going anywhere: the page underneath gets its address and title back. */
    _leaveRoute() {
        const page = this.actionService.currentController;
        if (page?.state && this._isHomeRoute) {
            router.replaceState(page.state, { replace: true, sync: true });
            this.titleService.setParts({ action: page.displayName });
        }
    }

    _resetSearch() {
        this.state.query = "";
        this.state.focusedIndex = 0;
        const input = this.searchInput.el;
        if (input) {
            input.value = "";
        }
    }
}

registry.category("main_components").add("fp_base.HomeMenu", {
    Component: FpHomeMenu,
});
