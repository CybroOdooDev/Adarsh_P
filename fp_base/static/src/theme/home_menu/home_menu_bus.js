/**
 * Shared entry points to open, close or toggle the home menu.
 *
 * The home menu is a main component; other parts of the web client (navbar,
 * web client) talk to it through the env bus. `pending` keeps an open request
 * made before the home menu has subscribed to the bus.
 */
export const HOME_MENU_EVENT = "FP_THEME:HOME_MENU";

export const homeMenuRequest = { pending: false };

export function openHomeMenu(env) {
    homeMenuRequest.pending = true;
    env.bus.trigger(HOME_MENU_EVENT, { mode: "open" });
}

export function toggleHomeMenu(env) {
    env.bus.trigger(HOME_MENU_EVENT, { mode: "toggle" });
}

export function closeHomeMenu(env) {
    homeMenuRequest.pending = false;
    env.bus.trigger(HOME_MENU_EVENT, { mode: "close" });
}
