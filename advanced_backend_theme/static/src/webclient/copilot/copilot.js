import { Component, markup, onWillStart, Plugin, proxy, signal, useListener, usePlugin } from "@odoo/owl";
import { browser } from "@web/core/browser/browser";
import { _t } from "@web/core/l10n/translation";
import { ORM } from "@web/core/orm_plugin";
import { registry } from "@web/core/registry";
import { services } from "@web/core/services";
import { ActionPlugin } from "@web/webclient/actions/action_plugin";
import { ThemePlugin } from "../theme/theme_plugin";
import { currentPageName } from "../topbar_menus/topbar_menus";

/** Whether the copilot panel is open, shared by its button and the panel. */
export class CopilotPlugin extends Plugin {
    static id = "advanced_backend_theme.CopilotPlugin";

    state = proxy({ open: false });

    toggle() {
        this.state.open = !this.state.open;
    }

    close() {
        this.state.open = false;
    }
}
services.add(CopilotPlugin);

/** Top bar button, shown when an administrator turned the copilot on. */
export class CopilotButton extends Component {
    static template = "advanced_backend_theme.CopilotButton";

    setup() {
        this.theme = usePlugin(ThemePlugin);
        this.copilot = usePlugin(CopilotPlugin);
    }
}

/**
 * Chat with Claude about the business data (mbt.copilot). It answers with
 * links to records, which the web client opens in place. The panel does not
 * block the page, so the person can follow a link and keep chatting.
 */
export class CopilotPanel extends Component {
    static template = "advanced_backend_theme.CopilotPanel";

    list = signal.ref();
    input = signal.ref();

    setup() {
        this.orm = usePlugin(ORM);
        this.action = usePlugin(ActionPlugin);
        this.copilot = usePlugin(CopilotPlugin);
        this.state = proxy({
            loaded: false,
            configured: true,
            messages: [],
            question: "",
            sending: false,
            error: null,
        });
        this.suggestions = [
            _t("Summarise the record I have open"),
            _t("What are my overdue activities?"),
            _t("Who are our top 5 customers this year?"),
        ];
        onWillStart(() => this.load());
        useListener(window, "keydown", (ev) => {
            if (ev.key === "Escape" && !document.querySelector(".modal")) {
                this.copilot.close();
            }
        });
    }

    async load() {
        const state = await this.orm.call("mbt.copilot", "get_state", []);
        this.state.configured = state.configured;
        this.state.messages = state.messages.map((message) => this.fromServer(message));
        this.state.loaded = true;
        this.scrollDown();
    }

    fromServer(message) {
        // The server sends sanitized HTML (see render_markdown in copilot.py).
        return message.role === "assistant" ? { role: "assistant", html: markup(message.html) } : message;
    }

    /** What the person has open, so "this record" means something. */
    currentPage() {
        const controller = this.action.currentController;
        const props = controller?.props || {};
        const resId = props.resId || controller?.currentState?.resId;
        return {
            title: currentPageName(),
            model: props.resModel || null,
            res_id: typeof resId === "number" ? resId : null,
            view_type: controller?.view?.type || null,
        };
    }

    async send(question = this.state.question) {
        question = question.trim();
        if (!question || this.state.sending) {
            return;
        }
        this.state.question = "";
        this.state.error = null;
        this.state.messages.push({ role: "user", text: question });
        this.state.sending = true;
        this.scrollDown();
        try {
            const answer = await this.orm.silent.call("mbt.copilot", "send", [question, this.currentPage()]);
            this.state.messages.push(this.fromServer(answer));
        } catch (error) {
            // Not saved on the server: put the question back to try again.
            this.state.messages.pop();
            this.state.question = question;
            this.state.error = error.data?.message || error.message || _t("Something went wrong.");
        } finally {
            this.state.sending = false;
            this.scrollDown();
            this.input()?.focus();
        }
    }

    async newChat() {
        await this.orm.call("mbt.copilot", "reset", []);
        Object.assign(this.state, { messages: [], error: null });
        this.input()?.focus();
    }

    onKeydown(ev) {
        if (ev.key === "Enter" && !ev.shiftKey && !ev.isComposing) {
            ev.preventDefault();
            this.send();
        }
    }

    scrollDown() {
        browser.requestAnimationFrame(() => {
            const list = this.list();
            if (list) {
                list.scrollTop = list.scrollHeight;
            }
        });
    }
}

export class CopilotContainer extends Component {
    static template = "advanced_backend_theme.CopilotContainer";
    static components = { CopilotPanel };

    setup() {
        this.theme = usePlugin(ThemePlugin);
        this.copilot = usePlugin(CopilotPlugin);
    }
}

registry.category("systray").add(
    "advanced_backend_theme.copilot",
    { Component: CopilotButton },
    { sequence: 24 }
);
registry.category("main_components").add("advanced_backend_theme.Copilot", { Component: CopilotContainer });
