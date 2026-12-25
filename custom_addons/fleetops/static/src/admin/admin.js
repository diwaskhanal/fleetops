/** @odoo-module **/
import { SlippyMap } from "@fleetops/map/slippy_map";

/* Small helpers for the admin pages. Every page also works without them, except the maps and adding lines. */

function closest(ev, name) {
    return ev.target.closest && ev.target.closest(`[data-foa-${name}]`);
}

function renumber(table) {
    table.querySelectorAll("[data-foa-pos]").forEach((el, i) => (el.textContent = i + 1));
}

/** A distance belongs to the stop before it, so it is measured again after the order or a place changed. */
function forgetDistance(row) {
    for (const r of [row, row && row.nextElementSibling]) {
        const input = r && r.querySelector(".foa-col-leg_km input");
        if (input) {
            input.value = "";
        }
    }
}

document.addEventListener("click", async (ev) => {
    const menu = closest(ev, "menu");
    if (menu) {
        const shell = document.querySelector(".foa-shell");
        let open;
        if (window.matchMedia("(max-width: 900px)").matches) {
            open = shell.classList.toggle("foa-open-menu");
        } else {
            open = !shell.classList.toggle("foa-small");
            document.cookie = `foa_menu=${open ? "wide" : "small"}; path=/; max-age=31536000; samesite=lax`;
        }
        menu.setAttribute("aria-expanded", open);
        return;
    }
    const overlay = document.querySelector(".foa-open-menu");
    if (overlay && !ev.target.closest(".foa-side")) {
        overlay.classList.remove("foa-open-menu");
        document.querySelector("[data-foa-menu]").setAttribute("aria-expanded", false);
    }
    const opener = closest(ev, "dialog");
    if (opener) {
        document.getElementById(opener.dataset.foaDialog).showModal();
        return;
    }
    if (closest(ev, "close")) {
        ev.target.closest("dialog").close();
        return;
    }
    if (closest(ev, "print")) {
        window.print();
        return;
    }
    const copy = closest(ev, "copy");
    if (copy) {
        const input = document.getElementById(copy.dataset.foaCopy);
        input.select();
        try {
            await navigator.clipboard.writeText(input.value);
            copy.textContent = "Copied";
        } catch {
            copy.textContent = "Press Ctrl+C";
        }
        return;
    }
    const add = closest(ev, "add");
    if (add) {
        const section = add.closest("section");
        const table = section.querySelector("[data-foa-rows]");
        const row = section.querySelector("template").content.querySelector("tr").cloneNode(true);
        const number = Number(table.dataset.next);
        table.dataset.next = number + 1;
        row.querySelectorAll("[name]").forEach((el) => (el.name = el.name.replace(".9999.", `.${number}.`)));
        table.tBodies[0].append(row);
        renumber(table);
        row.querySelector("select, input:not([type=hidden])").focus();
        return;
    }
    const row = ev.target.closest && ev.target.closest("[data-foa-row]");
    if (!row) {
        return;
    }
    const table = row.closest("table");
    if (closest(ev, "drop")) {
        const next = row.nextElementSibling;
        row.remove();
        forgetDistance(next);
        renumber(table);
    } else if (closest(ev, "up") && row.previousElementSibling) {
        row.previousElementSibling.before(row);
        table.querySelectorAll("[data-foa-row]").forEach(forgetDistance);
        renumber(table);
    } else if (closest(ev, "down") && row.nextElementSibling) {
        row.nextElementSibling.after(row);
        table.querySelectorAll("[data-foa-row]").forEach(forgetDistance);
        renumber(table);
    }
});

/** Fields that only matter for one choice, for example litres for fuel: data-fo-only="category:fuel". */
function showOnly(root) {
    for (const el of root.querySelectorAll("[data-fo-only]")) {
        const [name, value] = el.dataset.foOnly.split(":");
        const control = document.querySelector(`[name="${name}"]`);
        el.hidden = Boolean(control) && control.value !== value;
    }
}

document.addEventListener("change", (ev) => {
    if (ev.target.dataset && ev.target.dataset.foaSend) {
        ev.target.form.requestSubmit();
        return;
    }
    if (document.querySelector("[data-fo-only]")) {
        showOnly(document);
    }
    if (ev.target.closest(".foa-col-location_id")) {
        forgetDistance(ev.target.closest("tr"));
    }
});

document.addEventListener("submit", (ev) => {
    const question = ev.target.dataset.foaConfirm;
    if (question && !window.confirm(question)) {
        ev.preventDefault();
        return;
    }
    // A second click must not send the same thing twice.
    const button = ev.target.method === "post" && ev.target.closest(".foa-shell") && ev.submitter;
    if (button) {
        setTimeout(() => (button.disabled = true));
        setTimeout(() => (button.disabled = false), 8000);
    }
});

function pickPlace(el) {
    const map = new SlippyMap(el, {
        tiles: JSON.parse(el.dataset.tiles),
        onClick: el.dataset.fixed ? null : (p) => {
            lat.value = p.lat.toFixed(6);
            lng.value = p.lng.toFixed(6);
            show();
        },
    });
    const lat = document.querySelector("input[name=lat]") || { value: el.dataset.lat };
    const lng = document.querySelector("input[name=lng]") || { value: el.dataset.lng };
    const show = (move) => {
        const [a, b] = [Number(lat.value), Number(lng.value)];
        map.setMarkers(a || b ? [{ lat: a, lng: b, title: "This place" }] : []);
        if (move && (a || b)) {
            map.setView(a, b, 14);
        }
    };
    for (const input of [lat, lng]) {
        input.addEventListener?.("change", () => show(true));
    }
    show(true);
}

function seen(v) {
    if (v.minutes <= 10) {
        return "live now";
    }
    return v.minutes < 60 ? `seen ${v.minutes} min ago` : v.minutes < 2880 ? `seen ${Math.floor(v.minutes / 60)} h ago` : `seen ${Math.floor(v.minutes / 1440)} days ago`;
}

function liveMap(el) {
    const list = document.querySelector("[data-foa-live-list]");
    let map, vehicles = [], chosen = null;
    const select = (v) => {
        chosen = v.id;
        map.setView(v.lat, v.lng, Math.max(map.zoom, 12));
        draw();
    };
    const draw = () => {
        const v = vehicles.find((x) => x.id === chosen);
        map.setLines(v ? [{ points: v.line }] : []);
        map.setMarkers(vehicles.map((x) => ({ key: x.id, glide: 6000, lat: x.lat, lng: x.lng, title: `${x.name}, ${seen(x)}`, cls: x.minutes <= 10 ? "fo-pin-vehicle" : "fo-pin-old", onClick: () => select(x) })));
        list.replaceChildren(...vehicles.map((x) => {
            const button = document.createElement("button");
            button.type = "button";
            const name = document.createElement("strong");
            name.textContent = x.name;
            const info = document.createElement("small");
            info.textContent = [seen(x), x.driver, x.next_stop && `next: ${x.next_stop}`, x.late && "late"].filter(Boolean).join(" · ");
            button.append(name, info);
            button.addEventListener("click", () => select(x));
            if (x.id === chosen && x.trip_id) {
                const link = document.createElement("a");
                link.href = `/fleet/admin/shipments/${x.trip_id}`;
                link.textContent = `Open ${x.trip}`;
                button.append(link);
            }
            return button;
        }));
        if (!vehicles.length) {
            const p = document.createElement("p");
            p.textContent = "No vehicle has sent its position yet.";
            list.append(p);
        }
    };
    const load = async (first) => {
        const response = await fetch(el.dataset.foaLive, { credentials: "same-origin" });
        if (!response.ok) {
            return;
        }
        const data = await response.json();
        vehicles = data.vehicles;
        map = map || new SlippyMap(el, { tiles: data.tiles });
        draw();
        if (first) {
            map.fit(vehicles.map((v) => [v.lat, v.lng]));
        }
    };
    load(true).catch(() => (el.textContent = "The map could not be loaded."));
    setInterval(() => !document.hidden && load(false).catch(() => {}), 6000);
}

function init() {
    document.querySelectorAll("[data-foa-pick]").forEach(pickPlace);
    document.querySelectorAll("[data-foa-live]").forEach(liveMap);
    showOnly(document);
}
if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
} else {
    init();
}
