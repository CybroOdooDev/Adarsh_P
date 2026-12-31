import { Component, proxy, signal, usePlugin } from "@odoo/owl";
import { browser } from "@web/core/browser/browser";
import { Dropdown } from "@web/core/dropdown/dropdown";
import { DropdownGroup } from "@web/core/dropdown/dropdown_group";
import { DropdownItem } from "@web/core/dropdown/dropdown_item";
import { useDropdownState } from "@web/core/dropdown/dropdown_hooks";
import { _t, loadLanguages } from "@web/core/l10n/translation";
import { ORM } from "@web/core/orm_plugin";
import { registry } from "@web/core/registry";
import { user } from "@web/core/user";
import { ThemePlugin } from "../theme/theme_plugin";

const BOOKMARK_FIELDS = ["name", "url"];

/** The page shown, as a bookmark URL: /odoo/... with its query and anchor. */
export function currentPageUrl() {
    const { pathname, search, hash } = browser.location;
    return `${pathname}${search}${hash}`;
}

/** A name for the page shown: its title without the brand name after it. */
export function currentPageName() {
    const title = document.title || "";
    const parts = title.split(" - ");
    const name = parts.length > 1 ? parts.slice(0, -1).join(" - ") : title;
    return name.trim() || _t("Bookmark");
}

/**
 * Top bar menu with the user's own bookmarks (mbt.bookmark): pin the page
 * shown, open, rename or remove a bookmark. Bookmarks are plain links, so
 * the web client opens them without reloading the page.
 */
export class BookmarksMenu extends Component {
    static template = "advanced_backend_theme.BookmarksMenu";
    static components = { Dropdown, DropdownGroup, DropdownItem };

    nameInput = signal.ref();

    setup() {
        this.theme = usePlugin(ThemePlugin);
        this.orm = usePlugin(ORM);
        this.dropdown = useDropdownState();
        this.state = proxy({
            loaded: false,
            bookmarks: [],
            editingId: null,
            editName: "",
            currentUrl: "",
        });
    }

    get currentBookmark() {
        return this.state.bookmarks.find((bookmark) => bookmark.url === this.state.currentUrl);
    }

    async load() {
        this.state.currentUrl = currentPageUrl();
        this.state.editingId = null;
        this.state.bookmarks = await this.orm.searchRead("mbt.bookmark", [], BOOKMARK_FIELDS);
        this.state.loaded = true;
    }

    async addCurrentPage() {
        const url = this.state.currentUrl;
        if (!url.startsWith("/odoo")) {
            return;
        }
        const name = currentPageName();
        const [id] = await this.orm.create("mbt.bookmark", [{ name, url }]);
        this.state.bookmarks.push({ id, name, url });
        this.startRename({ id, name });
    }

    async remove(bookmark) {
        await this.orm.unlink("mbt.bookmark", [bookmark.id]);
        this.state.bookmarks = this.state.bookmarks.filter((b) => b.id !== bookmark.id);
    }

    startRename(bookmark) {
        this.state.editingId = bookmark.id;
        this.state.editName = bookmark.name;
        // The menu renders the input a few frames later.
        const focusInput = (tries) => {
            if (this.nameInput()) {
                this.nameInput().select();
            } else if (tries) {
                browser.requestAnimationFrame(() => focusInput(tries - 1));
            }
        };
        focusInput(10);
    }

    async saveRename(bookmark) {
        if (this.state.editingId !== bookmark.id) {
            return; // already saved (Enter) or cancelled (Escape)
        }
        const name = this.state.editName.trim();
        this.state.editingId = null;
        if (!name || name === bookmark.name) {
            return;
        }
        await this.orm.write("mbt.bookmark", [bookmark.id], { name });
        bookmark.name = name;
    }

    onRenameKeydown(ev, bookmark) {
        if (ev.key === "Enter") {
            ev.preventDefault();
            this.saveRename(bookmark);
        } else if (ev.key === "Escape") {
            ev.preventDefault();
            ev.stopPropagation();
            this.state.editingId = null;
        }
    }

    /** Let the web client follow the link, and close the menu. */
    onOpen() {
        this.dropdown.close();
    }
}

/**
 * Top bar menu that switches the interface language of the current user.
 * Only shown when more than one language is installed.
 */
export class LanguageMenu extends Component {
    static template = "advanced_backend_theme.LanguageMenu";
    static components = { Dropdown, DropdownGroup, DropdownItem };

    setup() {
        this.theme = usePlugin(ThemePlugin);
        this.orm = usePlugin(ORM);
        this.state = proxy({ languages: [] });
        this.loadLanguages();
    }

    async loadLanguages() {
        this.state.languages = await loadLanguages(this.orm);
    }

    get currentCode() {
        return user.lang || "en_US";
    }

    /** Short label for the button: "EN", "FR", "PT-BR"... */
    shortCode(code) {
        const [language, region] = code.split("_");
        const main = this.state.languages.filter(([other]) => other.startsWith(`${language}_`));
        return (main.length > 1 && region ? `${language}-${region}` : language).toUpperCase();
    }

    async select(code) {
        if (code === this.currentCode) {
            return;
        }
        await this.orm.write("res.users", [user.userId], { lang: code });
        browser.location.reload();
    }
}

registry
    .category("systray")
    .add("advanced_backend_theme.bookmarks", { Component: BookmarksMenu }, { sequence: 26 })
    .add("advanced_backend_theme.language", { Component: LanguageMenu }, { sequence: 27 });
