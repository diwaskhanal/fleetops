/** @odoo-module **/
import { SlippyMap, showTrip } from "@fleetops/map/slippy_map";

/** Maps on the pages of customers and drivers: <div data-fo-map="address of the data"/> */
async function start(el) {
    let map = null;
    const load = async (refit) => {
        const response = await fetch(el.dataset.foMap, { credentials: "same-origin" });
        if (!response.ok) {
            return;
        }
        const data = await response.json();
        map = map || new SlippyMap(el, { tiles: data.tiles });
        showTrip(map, data, refit);
    };
    try {
        await load(true);
    } catch {
        el.textContent = "The map could not be loaded.";
        return;
    }
    if (el.dataset.live) {
        setInterval(() => !document.hidden && load(false).catch(() => {}), 30000);
    }
}

function init() {
    document.querySelectorAll("[data-fo-map]").forEach(start);
}
if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
} else {
    init();
}
