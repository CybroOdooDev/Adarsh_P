import { Component, onWillStart, onWillUnmount, proxy, useListener, usePlugin } from "@odoo/owl";
import { browser } from "@web/core/browser/browser";
import { _t } from "@web/core/l10n/translation";
import { ORM } from "@web/core/orm_plugin";
import { registry } from "@web/core/registry";
import { user } from "@web/core/user";
import { useService } from "@web/core/utils/hooks";
import { ThemePlugin } from "../theme/theme_plugin";

// Same rule as FONT_NAME_RE in models/theme.py.
const FONT_NAME_RE = /^[A-Za-z0-9]+( [A-Za-z0-9]+){0,5}$/;
const MAX_IMAGE_SIZE = 2 * 1024 * 1024;
const IMAGE_TYPES = ["image/png", "image/jpeg", "image/gif", "image/webp", "image/vnd.microsoft.icon", "image/x-icon"];

/**
 * Theme drawer: every theme setting, previewed live on the page.
 * Save applies them for all users; Cancel (or Escape) restores the saved ones.
 * Only rendered for administrators (see ThemeSettingsContainer).
 */
export class ThemeSettingsPanel extends Component {
    static template = "advanced_backend_theme.ThemeSettingsPanel";

    setup() {
        this.theme = usePlugin(ThemePlugin);
        this.orm = usePlugin(ORM);
        this.notification = useService("notification");
        this.state = proxy({
            tab: "style",
            loaded: false,
            saving: false,
            values: {},
            customFont: "",
            customFontError: false,
            // Unsaved branding: brand_name, and for each picture its new base64
            // content, false (removed) or undefined (unchanged).
            branding: {},
            // What the drawer shows for each picture (URL or data URL).
            pictures: {},
            uploadError: null,
            // Copilot API key typed in the drawer (never the saved one).
            copilotKey: "",
            copilotKeyRemoved: false,
            copilotTesting: false,
            copilotTest: null,
        });
        this.tabs = [
            { key: "style", label: _t("Style") },
            { key: "colours", label: _t("Colours") },
            { key: "fonts", label: _t("Fonts") },
            { key: "branding", label: _t("Branding") },
            { key: "login", label: _t("Login") },
            { key: "features", label: _t("Features") },
        ];
        this.chatterPositions = [
            { key: "auto", label: _t("Automatic") },
            { key: "side", label: _t("Beside") },
            { key: "bottom", label: _t("Below") },
        ];
        this.featureSwitches = [
            {
                key: "line_search",
                label: _t("Search in lines"),
                help: _t("A search box above order lines and other lists inside a form, from 5 lines."),
            },
            {
                key: "record_preview",
                label: _t("Record preview"),
                help: _t("An eye button on list rows opens the record in a pop-up: check or edit it without leaving the list."),
            },
            {
                key: "print_preview",
                label: _t("Print preview"),
                help: _t("PDF reports open in a preview with Print and Download buttons."),
            },
        ];
        this.topbarSwitches = [
            {
                key: "bookmarks",
                label: _t("Bookmarks"),
                help: _t("Each user pins the pages they use most and opens them from the top bar."),
            },
            {
                key: "language_switcher",
                label: _t("Language menu"),
                help: _t("Change the interface language from the top bar. Shown when several languages are installed."),
            },
        ];
        this.copilotSwitch = {
            key: "copilot",
            label: _t("AI copilot"),
            help: _t("A chat panel for every user that answers with Claude. It can look records up, with each user's own access rights, but never changes anything."),
        };
        this.brandingSwitches = [
            {
                key: "hide_powered_by",
                label: _t("Hide \"Powered by Odoo\""),
                help: _t("On the login page and in website and portal footers."),
            },
            {
                key: "hide_database_manager",
                label: _t("Hide \"Manage Databases\""),
                help: _t("The link on the login page. To close the page itself, set list_db = False in the server configuration."),
            },
            {
                key: "hide_help_link",
                label: _t("Hide the Help link"),
                help: _t("\"Help\" in the user menu, which opens odoo.com."),
            },
            {
                key: "hide_odoo_account",
                label: _t("Hide \"My Subscription\""),
                help: _t("The odoo.com subscription page in the user menu."),
            },
            {
                key: "hide_upgrade_prompts",
                label: _t("Hide upgrade prompts"),
                help: _t("Community: settings that need Odoo Enterprise. Enterprise: the Studio icon in the top bar."),
            },
        ];
        this.colourSwitches = [
            {
                key: "pwa_colors",
                label: _t("Installed app"),
                help: _t("The title bar of Odoo installed as an app, its splash screen and the browser toolbar on phones."),
            },
            {
                key: "portal_colors",
                label: _t("Customer portal"),
                help: _t("Colours and font of the portal pages. With the Website app, the website's own theme is used instead."),
            },
            {
                key: "pos_colors",
                label: _t("Point of Sale"),
                help: _t("Buttons and highlights of the Point of Sale. Open sessions pick it up when they reload."),
            },
        ];
        this.themeLayouts = [
            { key: "classic", label: _t("Classic") },
            { key: "workspace", label: _t("Workspace") },
            { key: "banner", label: _t("Banner") },
            { key: "aurora", label: _t("Aurora") },
            { key: "studio", label: _t("Studio") },
        ];
        this.layouts = [
            { key: "top_menu", label: _t("Top menu") },
            { key: "sidebar", label: _t("Sidebar") },
            { key: "icon_bar", label: _t("Icon bar") },
            { key: "icon_panel", label: _t("Icons + panel") },
            { key: "apps_bar", label: _t("Apps bar") },
        ];
        this.topbarStyles = [
            { key: "solid", label: _t("Solid") },
            { key: "light", label: _t("Light") },
            { key: "glass", label: _t("Glass") },
        ];
        this.styleOptions = [
            {
                key: "tab_style",
                label: _t("Tabs"),
                columns: 4,
                options: [
                    { key: "default", label: _t("Default") },
                    { key: "underline", label: _t("Underline") },
                    { key: "pills", label: _t("Pills") },
                    { key: "segmented", label: _t("Segmented") },
                ],
            },
            {
                key: "button_style",
                label: _t("Buttons"),
                columns: 5,
                options: [
                    { key: "default", label: _t("Default") },
                    { key: "rounded", label: _t("Rounded") },
                    { key: "pill", label: _t("Pill") },
                    { key: "square", label: _t("Square") },
                    { key: "soft", label: _t("Soft") },
                ],
            },
            {
                key: "field_style",
                label: _t("Fields"),
                columns: 3,
                options: [
                    { key: "default", label: _t("Underline") },
                    { key: "filled", label: _t("Filled") },
                    { key: "outlined", label: _t("Outlined") },
                ],
            },
            {
                key: "checkbox_style",
                label: _t("Checkboxes"),
                columns: 3,
                options: [
                    { key: "default", label: _t("Square") },
                    { key: "round", label: _t("Round") },
                ],
            },
        ];
        this.popupAnimations = [
            { key: "default", label: _t("Default") },
            { key: "none", label: _t("None") },
            { key: "fade", label: _t("Fade") },
            { key: "zoom", label: _t("Zoom") },
            { key: "slide_up", label: _t("Slide up") },
            { key: "slide_end", label: _t("Slide in") },
        ];
        this.colorSchemes = [
            { key: "light", label: _t("Light") },
            { key: "dark", label: _t("Dark") },
            { key: "system", label: _t("Match device") },
        ];
        this.fontSizes = [
            { key: "xsmall", label: _t("XS") },
            { key: "small", label: _t("S") },
            { key: "medium", label: _t("Default") },
            { key: "large", label: _t("L") },
            { key: "xlarge", label: _t("XL") },
        ];
        this.loginStyles = [
            { key: "centered", label: _t("Centred card") },
            { key: "split", label: _t("Split screen") },
            { key: "glass", label: _t("Glass") },
            { key: "panel", label: _t("Side panel") },
            { key: "minimal", label: _t("Minimal") },
        ];
        this.loginSchemes = [
            { key: "light", label: _t("Light") },
            { key: "dark", label: _t("Dark") },
            { key: "auto", label: _t("Match device") },
        ];
        this.pictureFields = [
            { key: "logo", label: _t("Logo"), help: _t("Sidebar, icon bar and login page.") },
            { key: "favicon", label: _t("Browser tab icon"), help: _t("Square PNG or ICO, 64 × 64 or larger.") },
            {
                key: "app_icon",
                label: _t("App icon"),
                help: _t("Odoo installed as an app on phones and desktops. Square PNG, 512 × 512 (at least 192 × 192)."),
            },
        ];
        this.loginPicture = {
            key: "login_background",
            label: _t("Picture"),
            help: _t("Behind the form, or beside it in the split screen and side panel designs. Without one, a gradient of your colours."),
        };

        onWillStart(() => this.load());
        useListener(window, "keydown", (ev) => {
            if (ev.key === "Escape" && !document.querySelector(".modal")) {
                ev.stopPropagation();
                this.cancel();
            }
        }, { capture: true });
        onWillUnmount(() => this.fontsLink?.remove());
    }

    async load() {
        const settings = await this.orm.call("mbt.theme", "get_settings", []);
        this.settings = settings;
        this.state.values = { ...settings.values };
        this.state.customFont = settings.values.custom_font;
        this.state.branding = { brand_name: settings.branding.brand_name || "" };
        this.state.pictures = {
            logo: settings.branding.logo_url,
            favicon: settings.branding.favicon_url,
            login_background: settings.branding.login_background_url,
            app_icon: settings.branding.app_icon_url,
        };
        this.state.loaded = true;
        this.loadFontSamples();
    }

    /** Load the Google fonts of the list, only the glyphs of the "Aa" samples. */
    loadFontSamples() {
        const families = this.settings.fonts
            .filter((font) => font.google)
            .map((font) => `family=${encodeURIComponent(font.family)}`);
        if (!families.length) {
            return;
        }
        this.fontsLink = document.createElement("link");
        this.fontsLink.rel = "stylesheet";
        this.fontsLink.href = `https://fonts.googleapis.com/css2?${families.join("&")}&text=Aa&display=swap`;
        document.head.append(this.fontsLink);
    }

    // ------------------------------------------------------------------
    // Values
    // ------------------------------------------------------------------

    set(key, value) {
        this.state.values[key] = value;
        this.preview();
    }

    preview() {
        this.theme.preview({ ...this.state.values }, {
            brand_name: this.state.branding.brand_name.trim() || null,
            logo_url: this.state.pictures.logo || null,
        });
    }

    selectPreset(preset) {
        Object.assign(this.state.values, {
            color_preset: preset.key,
            primary_color: preset.primary,
            secondary_color: preset.secondary,
        });
        this.preview();
    }

    setColor(key, value) {
        this.state.values[key] = value.toLowerCase();
        this.state.values.color_preset = "custom";
        this.preview();
    }

    get autoDarkPrimary() {
        return !this.state.values.dark_primary_color;
    }

    toggleAutoDarkPrimary(auto) {
        this.set("dark_primary_color", auto ? "" : this.state.values.primary_color);
    }

    selectFont(font) {
        this.state.customFont = "";
        this.state.customFontError = false;
        Object.assign(this.state.values, { font_family: font.key, custom_font: "" });
        this.preview();
    }

    applyCustomFont() {
        const name = this.state.customFont.trim().replace(/\s+/g, " ");
        if (name && !FONT_NAME_RE.test(name)) {
            this.state.customFontError = true;
            return;
        }
        this.state.customFontError = false;
        this.state.customFont = name;
        this.set("custom_font", name);
    }

    fontStyle(font) {
        return font.family
            ? `font-family: "${font.family}", sans-serif`
            : "font-family: system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif";
    }

    setBrandName(value) {
        this.state.branding.brand_name = value;
        this.preview();
    }

    async uploadPicture(key, ev) {
        const file = ev.target.files[0];
        ev.target.value = "";
        if (!file) {
            return;
        }
        if (!IMAGE_TYPES.includes(file.type)) {
            this.state.uploadError = _t("Please choose a PNG, JPEG, GIF, WebP or ICO picture.");
            return;
        }
        if (file.size > MAX_IMAGE_SIZE) {
            this.state.uploadError = _t("This picture is larger than 2 MB.");
            return;
        }
        this.state.uploadError = null;
        const dataUrl = await new Promise((resolve, reject) => {
            const reader = new FileReader();
            reader.onload = () => resolve(reader.result);
            reader.onerror = reject;
            reader.readAsDataURL(file);
        });
        this.state.branding[key] = dataUrl.split(",")[1];
        this.state.pictures[key] = dataUrl;
        this.preview();
    }

    removePicture(key) {
        this.state.branding[key] = false;
        this.state.pictures[key] = null;
        this.preview();
    }

    get copilotKeyPlaceholder() {
        const info = this.settings.copilot;
        if (info.key_hint && !this.state.copilotKeyRemoved) {
            return _t("Saved key %s", info.key_hint);
        }
        return info.env_key ? _t("Using ANTHROPIC_API_KEY of the server") : "sk-ant-…";
    }

    setCopilotKey(value) {
        this.state.copilotKey = value;
        this.state.copilotTest = null;
    }

    removeCopilotKey() {
        this.state.copilotKey = "";
        this.state.copilotKeyRemoved = true;
        this.state.copilotTest = null;
    }

    /** Check the typed key (or the saved one) with the chosen model. */
    async testCopilot() {
        this.state.copilotTesting = true;
        try {
            const result = await this.orm.silent.call("mbt.copilot", "test_connection", [
                this.state.copilotKey.trim() || null,
                this.state.values.copilot_model,
            ]);
            this.state.copilotTest = { ok: true, message: _t("Connected: %s is ready.", result.model) };
        } catch (error) {
            this.state.copilotTest = { ok: false, message: error.data?.message || error.message };
        } finally {
            this.state.copilotTesting = false;
        }
    }

    // ------------------------------------------------------------------
    // Actions
    // ------------------------------------------------------------------

    resetToDefault() {
        this.state.values = { ...this.settings.defaults };
        this.state.customFont = "";
        this.state.customFontError = false;
        this.preview();
    }

    cancel() {
        this.theme.revert();
        this.theme.closePanel();
    }

    async save() {
        if (this.state.saving) {
            return;
        }
        this.state.saving = true;
        const defaultSchemeChanged = this.settings.values.color_scheme !== this.state.values.color_scheme;
        let result;
        try {
            const key = this.state.copilotKey.trim();
            result = await this.orm.call("mbt.theme", "save_settings", [
                { ...this.state.values },
                { ...this.state.branding },
                key || (this.state.copilotKeyRemoved ? "" : null),
            ]);
        } finally {
            this.state.saving = false;
        }
        this.theme.commit(result.values, result.branding);
        this.theme.closePanel();
        this.notification.add(_t("Theme saved for all users."), { type: "success" });
        // The light or dark stylesheet is chosen by the server when the page
        // loads: reload when the company default scheme may have changed it.
        if (defaultSchemeChanged) {
            const prefs = await this.orm.read("res.users", [user.userId], ["mbt_color_scheme"]);
            if (prefs[0]?.mbt_color_scheme === "default") {
                browser.location.reload();
            }
        }
    }
}

/** Renders the drawer while it is open, so its data loads on each opening. */
export class ThemeSettingsContainer extends Component {
    static template = "advanced_backend_theme.ThemeSettingsContainer";
    static components = { ThemeSettingsPanel };

    setup() {
        this.theme = usePlugin(ThemePlugin);
    }
}

registry.category("main_components").add("advanced_backend_theme.ThemeSettings", {
    Component: ThemeSettingsContainer,
});

/** Client action of the "Open Theme Settings" button in the Settings app. */
function openThemeSettings() {
    if (user.isSystem) {
        usePlugin(ThemePlugin).openPanel();
    }
}

registry.category("actions").add("advanced_backend_theme.open_theme_settings", openThemeSettings);
