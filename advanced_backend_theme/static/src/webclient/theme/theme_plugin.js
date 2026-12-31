import { Plugin, proxy, usePlugin } from "@odoo/owl";
import { ORM } from "@web/core/orm_plugin";
import { services } from "@web/core/services";
import { debounce } from "@web/core/utils/timing";
import { session } from "@web/session";

/**
 * Settings shown as a class ``mbt_<key>_<value>`` on <body>. Must match the
 * settings declared with ``body_class=True`` in models/theme.py, which sets
 * the same classes when the page is built.
 */
export const BODY_CLASS_KEYS = [
    "theme_layout",
    "layout",
    "topbar_style",
    "tab_style",
    "button_style",
    "field_style",
    "checkbox_style",
    "popup_animation",
    "chatter_position",
    "hide_powered_by",
    "hide_help_link",
    "hide_odoo_account",
    "hide_upgrade_prompts",
];

/** Same rule as body_class() in models/theme.py. */
function bodyClass(key, value) {
    if (typeof value === "boolean") {
        return value ? `mbt_${key}` : null;
    }
    return value ? `mbt_${key}_${value}` : null;
}

const PREVIEW_STYLE_ID = "mbt_preview_css";

/**
 * The backend theme as currently shown: saved settings, or the unsaved
 * values the theme drawer is previewing. Components (sidebar, drawer) read
 * ``state``; previews are applied to the page without reloading it.
 */
export class ThemePlugin extends Plugin {
    static id = "advanced_backend_theme.ThemePlugin";

    orm = usePlugin(ORM);

    setup() {
        const info = session.mbt_theme || {};
        this.saved = {
            values: { ...(info.values || {}) },
            branding: {
                brand_name: info.brand_name || null,
                logo_url: info.logo_url || null,
            },
        };
        this.state = proxy({
            values: { ...this.saved.values },
            branding: { ...this.saved.branding },
            panelOpen: false,
            previewError: null,
        });
        this.previewRequest = 0;
        this.refreshCss = debounce(() => this.loadPreviewCss(), 150);
    }

    openPanel() {
        this.state.panelOpen = true;
    }

    closePanel() {
        this.state.panelOpen = false;
    }

    /**
     * Show unsaved values (and branding) on the page.
     *
     * @param {Object} values all theme values
     * @param {Object} [branding] brand_name and logo_url to show
     */
    preview(values, branding) {
        const cssChanged = Object.keys(values).some(
            (key) => !BODY_CLASS_KEYS.includes(key) && values[key] !== this.state.values[key]
        );
        Object.assign(this.state.values, values);
        if (branding) {
            Object.assign(this.state.branding, branding);
        }
        this.applyBodyClasses();
        if (cssChanged) {
            this.refreshCss();
        }
    }

    /** Back to the saved settings. */
    revert() {
        this.refreshCss.cancel();
        this.previewRequest++;
        Object.assign(this.state.values, this.saved.values);
        Object.assign(this.state.branding, this.saved.branding);
        this.state.previewError = null;
        this.applyBodyClasses();
        document.getElementById(PREVIEW_STYLE_ID)?.remove();
    }

    /**
     * The settings were saved: they become the reference. The preview
     * stylesheet already matches them, so it stays.
     */
    commit(values, branding) {
        this.saved.values = { ...values };
        this.saved.branding = { brand_name: branding.brand_name, logo_url: branding.logo_url };
        Object.assign(this.state.values, this.saved.values);
        Object.assign(this.state.branding, this.saved.branding);
        this.applyBodyClasses();
    }

    applyBodyClasses() {
        const classList = document.body.classList;
        for (const key of BODY_CLASS_KEYS) {
            for (const cls of [...classList]) {
                if (cls === `mbt_${key}` || cls.startsWith(`mbt_${key}_`)) {
                    classList.remove(cls);
                }
            }
            const cls = bodyClass(key, this.state.values[key]);
            if (cls) {
                classList.add(cls);
            }
        }
    }

    async loadPreviewCss() {
        const request = ++this.previewRequest;
        let css;
        try {
            css = await this.orm.silent.call("mbt.theme", "preview_css", [
                { ...this.state.values },
            ]);
        } catch (error) {
            if (request === this.previewRequest) {
                this.state.previewError = error.data?.message || error.message;
            }
            return;
        }
        if (request !== this.previewRequest) {
            return; // a newer preview (or a revert) happened meanwhile
        }
        this.state.previewError = null;
        let style = document.getElementById(PREVIEW_STYLE_ID);
        if (!style) {
            style = document.createElement("style");
            style.id = PREVIEW_STYLE_ID;
            // After /my_theme/theme.css, so it wins.
            document.head.append(style);
        }
        style.textContent = css;
    }
}

services.add(ThemePlugin);
