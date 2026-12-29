import { onWillDestroy, useState } from "@odoo/owl";
import { browser } from "@web/core/browser/browser";
import { useBus } from "@web/core/utils/hooks";
import { patch } from "@web/core/utils/patch";
import { NavBar } from "@web/webclient/navbar/navbar";
import { appIconUrl } from "../home_menu/home_menu";
import { toggleHomeMenu } from "../home_menu/home_menu_bus";

// Sizes of the menu panels in px; keep in step with navbar.scss.
const COLUMN_WIDTH = 216;
const TABS_WIDTH = 226;
const PANEL_MARGIN = 60;
const ROW_HEIGHT = 34;
const TITLE_HEIGHT = 44;
/** Height a column may take before the panel gets one more. */
const COLUMN_HEIGHT = 340;
/** Most columns of a panel, on a laptop and on a wide screen. */
const MAX_COLUMNS = 3;
const MAX_COLUMNS_WIDE = 4;
const WIDE_SCREEN = 1500;
/** Time the pointer rests on a tab before it opens, in ms. */
const TAB_DELAY = 90;

/** The menu that opens the action `actionId`: `menu` or one of its descendants. */
function findMenu(menu, actionId) {
    if (!menu.childrenTree.length) {
        return menu.actionID === actionId ? menu : undefined;
    }
    for (const child of menu.childrenTree) {
        const found = findMenu(child, actionId);
        if (found) {
            return found;
        }
    }
    return undefined;
}

/** Entries of a block: the menus, with the deeper groups as sub titles. */
function flatten(menus) {
    return menus.flatMap((menu) =>
        menu.childrenTree.length
            ? [{ menu, isTitle: true }, ...flatten(menu.childrenTree)]
            : [{ menu, isTitle: false }]
    );
}

patch(NavBar.prototype, {
    setup() {
        super.setup();
        this.fpNav = useState({ sectionId: null, menuId: null, tabId: null });
        this._fpTabTimer = null;
        onWillDestroy(() => browser.clearTimeout(this._fpTabTimer));
        const update = () => this._updateFpSection();
        useBus(this.env.bus, "ACTION_MANAGER:UI-UPDATED", update);
        useBus(this.env.bus, "MENUS:APP-CHANGED", update);
        update();
    },

    /**
     * Find the menu section of the page on screen. A page that is in no menu
     * (e.g. opened from a button) keeps the section it was opened from.
     */
    _updateFpSection() {
        const sections = this.currentAppSections;
        const actionId = this.actionService.currentController?.action?.id;
        let menu;
        const section = actionId && sections.find((s) => (menu = findMenu(s, actionId)));
        if (section) {
            this.fpNav.sectionId = section.id;
            this.fpNav.menuId = menu.id;
        } else if (!sections.some((s) => s.id === this.fpNav.sectionId)) {
            this.fpNav.sectionId = null;
            this.fpNav.menuId = null;
        }
    },

    get fpAppIcon() {
        return this.currentApp && appIconUrl(this.currentApp);
    },

    /** Value of aria-current for a section, or for the menu holding several. */
    fpCurrent(...sections) {
        return sections.some((s) => s.id === this.fpNav.sectionId) ? "true" : undefined;
    },

    // ------------------------------------------------------------------
    // Menu panels
    // ------------------------------------------------------------------

    /** Blocks of a section: its own menus first, then one block per group. */
    fpBlocks(section) {
        const own = section.childrenTree.filter((menu) => !menu.childrenTree.length);
        const groups = section.childrenTree.filter((menu) => menu.childrenTree.length);
        return [
            ...(own.length ? [{ id: "own", entries: flatten(own) }] : []),
            ...groups.map((g) => ({ id: g.id, name: g.name, entries: flatten(g.childrenTree) })),
        ];
    },

    /** Columns for the longest of `sections`, as many as the window has room for. */
    fpColumns(sections, hasTabs) {
        const wanted = sections.map((section) => {
            const blocks = this.fpBlocks(section);
            const height = blocks.reduce(
                (sum, b) => sum + b.entries.length * ROW_HEIGHT + (b.name ? TITLE_HEIGHT : 0),
                0
            );
            return Math.min(blocks.length, Math.ceil(height / COLUMN_HEIGHT));
        });
        const room = browser.innerWidth - PANEL_MARGIN - (hasTabs ? TABS_WIDTH : 0);
        const most = browser.innerWidth < WIDE_SCREEN ? MAX_COLUMNS : MAX_COLUMNS_WIDE;
        const fitting = Math.min(most, Math.floor(room / COLUMN_WIDTH));
        return Math.max(1, Math.min(fitting, Math.max(...wanted)));
    },

    /** Section shown in the "More" panel: the tab, else the one of the page, else the first. */
    fpTab(sections) {
        const groups = sections.filter((s) => s.childrenTree.length);
        return (
            groups.find((s) => s.id === this.fpNav.tabId) ||
            groups.find((s) => s.id === this.fpNav.sectionId) ||
            groups[0]
        );
    },

    onFpTab(section, delay = 0) {
        browser.clearTimeout(this._fpTabTimer);
        this._fpTabTimer = browser.setTimeout(() => (this.fpNav.tabId = section.id), delay);
    },

    onFpTabHover(section) {
        this.onFpTab(section, TAB_DELAY);
    },

    onFpTabLeave() {
        browser.clearTimeout(this._fpTabTimer);
    },

    onFpMoreToggled(isOpen) {
        if (!isOpen) {
            browser.clearTimeout(this._fpTabTimer);
            this.fpNav.tabId = null;
        }
    },

    /** The apps button opens the full-screen home menu instead of a dropdown. */
    onFpHomeToggle() {
        toggleHomeMenu(this.env);
    },

});
