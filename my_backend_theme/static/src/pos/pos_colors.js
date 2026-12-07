import { session } from "@web/session";

/**
 * Point of Sale with the "Point of Sale" colour switch on: the theme
 * stylesheet comes with the page (session info) rather than from
 * /my_theme/theme.css, so it also applies when the POS runs offline.
 * See ir.http.session_info and pos_colors.scss.
 */
const css = session.mbt_theme?.css;
if (css) {
    const style = document.createElement("style");
    style.id = "mbt_pos_theme_css";
    style.textContent = css;
    document.head.append(style);
    const mark = () => document.body.classList.add("mbt_pos_colors");
    if (document.body) {
        mark();
    } else {
        document.addEventListener("DOMContentLoaded", mark, { once: true });
    }
}
