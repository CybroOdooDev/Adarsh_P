import { animationFrame, drag, queryAll } from "@odoo/hoot-dom";
import { registry } from "@web/core/registry";

const APP = ".o_fp_page:first .o_fp_app";
let before = [];

const xmlids = () => [...queryAll(".o_fp_app")].map((el) => el.dataset.menuXmlid);

function expectOrder(expected, what) {
    const found = xmlids().slice(0, expected.length);
    if (found.join() !== expected.join()) {
        throw new Error(`${what}: expected ${expected}, found ${found}`);
    }
}

registry.category("web_tour.tours").add("fp_home_menu_tour", {
    steps: () => [
        {
            content: "A click on the grip opens nothing",
            trigger: `${APP}:eq(0) .o_fp_app_grip`,
            async run({ click }) {
                before = xmlids();
                await click();
            },
        },
        {
            content: "Move the first app to the third place",
            trigger: `.o_fp_home_menu ${APP}:eq(0) .o_fp_app_grip`,
            async run() {
                const tile = (index) => `.o_fp_app[data-menu-xmlid='${before[index]}'] .o_fp_app_tile`;
                const { moveTo, drop } = await drag(this.anchor);
                // over the apps between, as a pointer does
                for (const index of [1, 2]) {
                    await moveTo(tile(index));
                    await animationFrame();
                }
                await drop();
            },
        },
        {
            content: "The apps between moved up, the home menu is still there",
            trigger: ".o_fp_home_menu .o_fp_pages:not(.o_fp_pages_arranging)",
            async run({ waitFor }) {
                const [first, second, third, fourth] = before;
                await waitFor(`${APP}:eq(2)[data-menu-xmlid='${first}']`);
                expectOrder([second, third, first, fourth], "Home menu");
                const rail = [...queryAll(".o_fp_side_app")].map((el) => el.dataset.menuXmlid);
                if (rail.join() !== xmlids().join()) {
                    throw new Error("The sidebar does not follow the order of the home menu");
                }
            },
        },
        {
            content: "A click on an app still opens it",
            trigger: `${APP}[data-menu-xmlid='fp_base.menu_fp_root'] .o_fp_app_tile`,
            run: "click",
        },
        {
            content: "The home menu is closed",
            trigger: "body:not(.o_fp_home_open) .o_fp_dashboard",
        },
    ],
});
