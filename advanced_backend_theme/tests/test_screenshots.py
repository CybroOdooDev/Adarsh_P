#############################################################################
#
#    Cybrosys Technologies Pvt. Ltd.
#
#    Copyright (C) 2026-TODAY Cybrosys Technologies(<https://www.cybrosys.com>)
#    Author: Cybrosys Techno Solutions (odoo@cybrosys.com)
#
#    You can modify it under the terms of the GNU LESSER
#    GENERAL PUBLIC LICENSE (LGPL v3), Version 3.
#
#    This program is distributed in the hope that it will be useful,
#    but WITHOUT ANY WARRANTY; without even the implied warranty of
#    MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#    GNU LESSER GENERAL PUBLIC LICENSE (LGPL v3) for more details.
#
#    You should have received a copy of the GNU LESSER GENERAL PUBLIC LICENSE
#    (LGPL v3) along with this program.
#    If not, see <https://www.gnu.org/licenses/>.
#
#############################################################################
"""Screenshots of every screen layout, for review. Not part of the test suite.

Run on demand (``tools/dev.sh shots <db>``, or ``--test-tags mbt_screenshots``).
The pictures are written to ``<screenshots dir>/<db>/screenshots`` (Odoo's
``--screenshots`` option, ``/tmp/odoo_tests`` by default), named
``mbt_<layout>_<light|dark>_<view>_...png``.
"""
from contextlib import contextmanager
from unittest.mock import patch

from odoo.tests import HttpCase, tagged
from odoo.tests.common import ChromeBrowser

from odoo.addons.advanced_backend_theme.tests.common import reset_theme_settings

SHOT_SIGNAL = "mbt:screenshot:"

# Each layout with the menu position it is shown with.
LAYOUTS = {
    "classic": "top_menu",
    "workspace": "sidebar",
    "banner": "top_menu",
    "aurora": "icon_panel",
    "studio": "icon_panel",
}
USER_MENU = ".o_menu_systray .o_user_menu"
MESSAGES_MENU = ".o_menu_systray button:has([data-icon=forum])"

# Takes a screenshot, opens a top bar menu, takes another, then succeeds.
# Things that move (onboarding pointer, text cursor, animations) are hidden
# so that two runs give the same pictures and can be compared.
SCRIPT = """
(async () => {
    const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
    const style = document.createElement("style");
    style.textContent = `
        .o_tour_pointer { display: none !important; }
        *, *::before, *::after { caret-color: transparent !important; animation: none !important; transition: none !important; }
    `;
    document.head.append(style);
    document.activeElement?.blur();
    await wait(800);
    console.log("%(signal)s%(name)s");
    await wait(700);
    document.querySelector("%(menu)s")?.click();
    await wait(800);
    console.log("%(signal)s%(name)s_menu");
    await wait(700);
    console.log("test successful");
})();
"""


@contextmanager
def screenshots_on_signal():
    """Let the page ask for a screenshot with ``console.log(SHOT_SIGNAL + name)``."""
    handle_console = ChromeBrowser._handle_console

    def _handle_console(browser, type, args=None, **kw):  # pylint: disable=redefined-builtin
        value = str((args or [{}])[0].get("value", ""))
        if value.startswith(SHOT_SIGNAL):
            name = value.removeprefix(SHOT_SIGNAL)
            return browser.take_screenshot(prefix=f"mbt_{name}_")
        return handle_console(browser, type, args=args, **kw)

    with patch.object(ChromeBrowser, "_handle_console", _handle_console):
        yield


@tagged("-standard", "mbt_screenshots", "post_install", "-at_install")
class TestScreenshots(HttpCase):

    def _shoot(self, layout, scheme, view, url, menu):
        reset_theme_settings(self.env)
        self.env["mbt.theme"].save_settings({
            "theme_layout": layout,
            "layout": LAYOUTS[layout],
            "color_scheme": scheme,
        })
        # Enterprise's per-user colour scheme wins over the company default.
        self.env.ref("base.user_admin").mbt_color_scheme = scheme
        code = SCRIPT % {"signal": SHOT_SIGNAL, "name": f"{layout}_{scheme}_{view}", "menu": menu}
        with screenshots_on_signal():
            self.browser_js(url, code, ready="!!document.querySelector('.o_action_manager .o_content')",
                            login="admin")

    def _form_url(self):
        """A form with a status bar when Sales is installed, else a contact."""
        if "sale.order" not in self.env:
            return f"/odoo/action-base.action_partner_form/{self.env.ref('base.partner_admin').id}"
        order = self.env["sale.order"].search([], limit=1, order="id")
        if not order:
            product = self.env["product.product"].create({"name": "MBT Screenshot Chair", "list_price": 70})
            order = self.env["sale.order"].create({
                "partner_id": self.env.ref("base.partner_admin").id,
                "order_line": [(0, 0, {"product_id": product.id})],
            })
        return f"/odoo/action-sale.action_quotations_with_onboarding/{order.id}"

    def _shoot_layout(self, layout):
        for scheme in ("light", "dark"):
            self._shoot(layout, scheme, "list", "/odoo/action-base.action_partner_form?view_type=list", MESSAGES_MENU)
            self._shoot(layout, scheme, "form", self._form_url(), USER_MENU)

    def test_classic(self):
        self._shoot_layout("classic")

    def test_workspace(self):
        self._shoot_layout("workspace")

    def test_banner(self):
        self._shoot_layout("banner")

    def test_aurora(self):
        self._shoot_layout("aurora")

    def test_studio(self):
        self._shoot_layout("studio")
