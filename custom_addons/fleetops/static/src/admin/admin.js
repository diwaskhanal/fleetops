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

/** A small message in the corner. Good news leaves by itself, a problem stays until it is closed. */
function toast(kind, text) {
    const box = document.querySelector("[data-foa-toasts]");
    if (!box) {
        return;
    }
    const el = document.createElement("div");
    el.className = `foa-toast foa-toast-${kind}`;
    el.setAttribute("role", kind === "danger" ? "alert" : "status");
    const span = document.createElement("span");
    span.textContent = text;
    const close = document.createElement("button");
    close.type = "button";
    close.dataset.foaToastClose = "1";
    close.setAttribute("aria-label", "Close");
    close.textContent = "×";
    el.append(span, close);
    box.append(el);
    leaveSoon(el);
}

function leaveSoon(el) {
    if (!el.classList.contains("foa-toast-danger")) {
        setTimeout(() => hideToast(el), 5000);
    }
}

function hideToast(el) {
    el.classList.add("foa-toast-gone");
    setTimeout(() => el.remove(), 300);
}

/** Asks one question in the style of the page. The answer button says what will happen. */
function askFirst(question, answer, danger) {
    return new Promise((resolve) => {
        const box = document.createElement("dialog");
        box.className = "fo-dialog foa-ask foa-ask-small";
        const text = document.createElement("p");
        text.textContent = question;
        const end = document.createElement("div");
        end.className = "foa-ask-end";
        const [no, yes] = [document.createElement("button"), document.createElement("button")];
        no.type = yes.type = "button";
        no.className = "btn btn-light";
        no.textContent = "Back";
        yes.className = danger ? "btn btn-danger" : "btn btn-primary";
        yes.textContent = answer;
        no.addEventListener("click", () => box.close("no"));
        yes.addEventListener("click", () => box.close("yes"));
        box.addEventListener("close", () => {
            box.remove();
            resolve(box.returnValue === "yes");
        });
        end.append(no, yes);
        box.append(text, end);
        document.body.append(box);
        box.showModal();
        no.focus();
    });
}

/** Approve and the like, without leaving the page. */
async function answerInPlace(form, button) {
    const card = form.closest("[data-foa-decide]");
    card.classList.add("foa-busy");
    let result;
    try {
        const data = new FormData(form);
        data.set("inline", "1");
        const response = await fetch(form.action, { method: "POST", body: data, credentials: "same-origin" });
        result = response.ok && (response.headers.get("content-type") || "").includes("json") ? await response.json() : null;
    } catch {
        result = null;
    }
    card.classList.remove("foa-busy");
    if (!result) {
        toast("danger", "This did not work. Load the page again and check what was saved.");
        return;
    }
    toast(result.ok ? "success" : "danger", result.text);
    if (!result.ok) {
        button.disabled = false;
        return;
    }
    form.closest("dialog")?.close();
    for (const el of document.querySelectorAll("[data-foa-waiting]")) {
        el.textContent = result.waiting;
        el.hidden = !result.waiting;
    }
    for (const el of document.querySelectorAll("[data-foa-count]")) {
        const count = result.counts?.[el.dataset.foaCount] || 0;
        el.textContent = count;
        el.hidden = !count;
    }
    const list = card.closest("[data-foa-decisions]");
    card.classList.add("foa-decided");
    setTimeout(() => {
        card.remove();
        if (list && !list.querySelector("[data-foa-decide]")) {
            list.querySelector(".foa-done").hidden = false;
        }
    }, 350);
}

document.addEventListener("click", async (ev) => {
    const gone = closest(ev, "toast-close");
    if (gone) {
        hideToast(gone.closest(".foa-toast"));
        return;
    }
    // a click next to a dialog closes it
    if (ev.target.matches?.("dialog.fo-dialog[open]") && ev.detail) {
        const r = ev.target.getBoundingClientRect();
        if (ev.clientX < r.left || ev.clientX > r.right || ev.clientY < r.top || ev.clientY > r.bottom) {
            ev.target.close();
            return;
        }
    }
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
    const form = ev.target;
    const question = form.dataset.foaConfirm;
    if (question && !form.dataset.foaSure) {
        ev.preventDefault();
        const sender = ev.submitter;
        askFirst(question, (sender && sender.textContent.trim()) || "Yes", !sender || /danger/.test(sender.className)).then((sure) => {
            if (sure) {
                form.dataset.foaSure = "1";
                form.requestSubmit(sender);
                delete form.dataset.foaSure;
            }
        });
        return;
    }
    if (form.method === "post" && form.closest("[data-foa-decide]")) {
        ev.preventDefault();
        const sender = ev.submitter || form.querySelector("[type=submit]");
        sender.disabled = true;
        answerInPlace(form, sender).finally(() => (sender.disabled = false));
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
        list?.replaceChildren(...vehicles.map((x) => {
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
        if (list && !vehicles.length) {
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
    document.querySelectorAll(".foa-toast").forEach(leaveSoon);
    const here = document.querySelector(".foa-menu .foa-link.active");
    if (here && here.offsetTop + 60 > here.closest(".foa-menu").clientHeight) {
        here.closest(".foa-menu").scrollTop = here.offsetTop - 200;
    }
    document.querySelectorAll("[data-foa-pick]").forEach(pickPlace);
    document.querySelectorAll("[data-foa-live]").forEach(liveMap);
    showOnly(document);
}
if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
} else {
    init();
}
