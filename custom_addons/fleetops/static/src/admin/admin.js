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
    refreshCounts().catch(() => {});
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
    const move = closest(ev, "move");
    if (move) {
        moveTicket(move.closest("[data-foa-ticket]"), move);
        return;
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
    if (ev.target.closest?.("[data-foa-upload]")) {
        showPhoto(ev.target);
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

/** Cards of a board: moving one does the same as the button on its page. The server decides whether it may. */
async function moveTicket(ticket, item) {
    const board = ticket.closest("[data-foa-board]");
    if (item.dataset.question && !(await askFirst(item.dataset.question, item.textContent.trim(), false))) {
        return;
    }
    ticket.classList.add("foa-busy");
    let result = null;
    try {
        const data = new FormData();
        data.set("csrf_token", board.dataset.token);
        data.set("inline", "1");
        const response = await fetch(`${board.dataset.base}/${ticket.dataset.foaTicket}/do/${item.dataset.key}`, { method: "POST", body: data, credentials: "same-origin" });
        result = response.ok ? await response.json() : null;
        const page = await fetch(location.href, { credentials: "same-origin" });
        const fresh = new DOMParser().parseFromString(await page.text(), "text/html").querySelector("[data-foa-board]");
        if (fresh) {
            board.replaceChildren(...fresh.childNodes);
        }
    } catch {
        result = result || null;
    }
    ticket.classList.remove("foa-busy");
    toast(result?.ok ? "success" : "danger", result?.text || "This did not work. Load the page again and check what was saved.");
}

let dragged = null;
function moveTo(lane) {
    return dragged && lane && dragged.querySelector(`[data-foa-move="${lane.dataset.foaLane}"]`);
}
document.addEventListener("dragstart", (ev) => {
    dragged = closest(ev, "ticket");
    if (!dragged) {
        return;
    }
    ev.dataTransfer.effectAllowed = "move";
    ev.dataTransfer.setData("text/plain", dragged.dataset.foaTicket);
    dragged.classList.add("foa-dragged");
    for (const lane of dragged.closest("[data-foa-board]").querySelectorAll("[data-foa-lane]")) {
        lane.classList.toggle("foa-lane-can", Boolean(moveTo(lane)));
    }
});
document.addEventListener("dragover", (ev) => {
    const lane = dragged && closest(ev, "lane");
    document.querySelectorAll(".foa-lane-over").forEach((el) => el !== lane && el.classList.remove("foa-lane-over"));
    if (moveTo(lane)) {
        ev.preventDefault();
        lane.classList.add("foa-lane-over");
    }
});
document.addEventListener("drop", (ev) => {
    const item = dragged && moveTo(closest(ev, "lane"));
    if (item) {
        ev.preventDefault();
        moveTicket(dragged, item);
    }
});
document.addEventListener("dragend", () => {
    document.querySelectorAll(".foa-lane-can, .foa-lane-over, .foa-dragged").forEach((el) => el.classList.remove("foa-lane-can", "foa-lane-over", "foa-dragged"));
    dragged = null;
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

function node(tag, cls, text) {
    const el = document.createElement(tag);
    el.className = cls || "";
    el.textContent = text || "";
    return el;
}

/** The road behind the vehicle and the road that is left. */
function splitRoad(v) {
    if (v.line.length < 2) {
        return [v.line, v.line];
    }
    const stretch = Math.cos((v.lat * Math.PI) / 180);
    let best = 0, near = Infinity;
    v.line.forEach(([lat, lng], i) => {
        const far = (lat - v.lat) ** 2 + ((lng - v.lng) * stretch) ** 2;
        if (far < near) {
            [near, best] = [far, i];
        }
    });
    const here = [v.lat, v.lng];
    return [[...v.line.slice(0, best + 1), here], [here, ...v.line.slice(best + 1)]];
}

function liveMap(el) {
    const list = document.querySelector("[data-foa-live-list]");
    const find = document.querySelector("[data-foa-live-find]");
    const count = document.querySelector("[data-foa-live-count]");
    let map, all = [], vehicles = [], chosen = null;
    // every typed word must be somewhere in what we know about the vehicle
    const pick = () => {
        const words = (find?.value || "").toLowerCase().split(/\s+/).filter(Boolean);
        vehicles = all.filter((x) => {
            const about = [x.name, x.plate, x.driver, x.customer, x.from, x.to, x.trip].join(" ").toLowerCase();
            return words.every((w) => about.includes(w));
        });
        if (!vehicles.some((x) => x.id === chosen)) {
            chosen = null;
        }
        if (count) {
            count.textContent = words.length ? `${vehicles.length} of ${all.length} vehicles` : `${all.length} vehicle${all.length === 1 ? "" : "s"} on the map`;
        }
    };
    const select = (id) => {
        chosen = chosen === id ? null : id;
        draw();
        const v = vehicles.find((x) => x.id === chosen);
        map.fit(v ? [[v.lat, v.lng], ...v.stops.map((s) => [s.lat, s.lng]), ...v.line] : vehicles.map((x) => [x.lat, x.lng]));
        list?.querySelector(".foa-chosen")?.scrollIntoView({ block: "nearest" });
    };
    const draw = () => {
        const v = vehicles.find((x) => x.id === chosen);
        const [past, ahead] = v ? splitRoad(v) : [[], []];
        map.setLines(v ? [{ points: past, cls: "fo-line-past" }, { points: ahead }] : []);
        const pins = vehicles.map((x) => ({
            key: x.id, glide: 6000, lat: x.lat, lng: x.lng, title: `${x.name}, ${seen(x)}`, onClick: () => select(x.id), label: x.id === chosen ? x.name : "",
            cls: (x.minutes <= 10 ? "fo-pin-vehicle" : "fo-pin-old") + (v && x !== v ? " fo-pin-quiet" : ""),
        }));
        const stops = v ? v.stops.map((s, i) => ({
            lat: s.lat, lng: s.lng, text: String(s.n), title: s.name, label: s.name,
            cls: `fo-pin-${s.kind}${s.state === "done" ? " fo-pin-done" : ""}${i === v.stops.length - 1 ? " fo-pin-goal" : ""}`,
        })) : [];
        map.setMarkers([...stops, ...pins]);
        list?.replaceChildren(...vehicles.map((x) => {
            const card = node("div", "foa-live-one" + (x.id === chosen ? " foa-chosen" : ""));
            const button = node("button");
            button.type = "button";
            button.setAttribute("aria-expanded", x.id === chosen);
            const pic = node("span", "foa-pic foa-pic-small" + (x.photo ? " foa-photo" : ""));
            const img = document.createElement("img");
            img.alt = "";
            img.src = x.photo || `/fleetops/static/src/img/${x.kind}.svg`;
            pic.append(img);
            const words = node("span", "foa-card-text");
            words.append(node("strong", "", x.name), node("small", "", [x.plate, x.driver].filter(Boolean).join(" · ")), node("small", "", x.to ? `Going to ${x.to}` : "No trip now"));
            button.append(pic, words);
            if (x.late) {
                button.append(node("span", "foa-badge foa-red", "Late"));
            }
            button.addEventListener("click", () => select(x.id));
            card.append(button);
            if (x.id === chosen) {
                const facts = node("dl", "foa-live-facts");
                for (const [name, value] of [["From", x.from], ["Next stop", x.next_stop], ["Going to", x.to], ["Arrives about", x.arrives], ["Driver", x.driver], ["For", x.customer], ["Position", seen(x)]]) {
                    if (value) {
                        facts.append(node("dt", "", name), node("dd", "", value));
                    }
                }
                card.append(facts);
                if (x.trip_id) {
                    const link = node("a", "btn btn-outline-secondary btn-sm", "Open the shipment");
                    link.href = `/fleet/admin/shipments/${x.trip_id}`;
                    card.append(link);
                }
            }
            return card;
        }));
        if (list && !vehicles.length) {
            list.append(node("p", "", all.length ? "No vehicle on the map fits. A vehicle shows up here once it has sent its position." : "No vehicle has sent its position yet."));
        }
    };
    const load = async (first) => {
        const response = await fetch(el.dataset.foaLive, { credentials: "same-origin" });
        if (!response.ok) {
            return;
        }
        const data = await response.json();
        all = data.vehicles;
        pick();
        map = map || new SlippyMap(el, { tiles: data.tiles });
        draw();
        if (first) {
            map.fit(vehicles.map((v) => [v.lat, v.lng]));
        }
    };
    find?.addEventListener("input", () => {
        if (!map) {
            return;
        }
        pick();
        draw();
        if (vehicles.length && !chosen) {
            map.fit(vehicles.map((v) => [v.lat, v.lng]));
        }
    });
    find?.addEventListener("keydown", (ev) => {
        if (ev.key === "Enter" && map && vehicles.length && vehicles[0].id !== chosen) {
            select(vehicles[0].id);
        }
    });
    load(true).catch(() => (el.textContent = "The map could not be loaded."));
    setInterval(() => !document.hidden && load(false).catch(() => {}), 6000);
}

/** On the shipment form: vehicles and drivers that are busy at the chosen times cannot be picked. */
function watchFree(form) {
    const field = (name) => form.elements[name];
    const booking = Boolean(form.dataset.foaBooking);
    const names = booking ? ["preferred_vehicle_id", "wished_driver_id"] : ["vehicle_id", "driver_id"];
    if (!names.every((n) => field(n)) || !field("scheduled_start") || !field("expected_delivery")) {
        return;
    }
    const words = new Map();
    let turn = 0;
    const look = async () => {
        const mine = ++turn;
        const query = new URLSearchParams({ start: field("scheduled_start").value, end: field("expected_delivery").value, trip: booking ? "" : form.dataset.foaFree });
        if (booking) {
            query.set("booking", form.dataset.foaFree);
            query.set("kind", field("vehicle_type").value);
        }
        const response = await fetch(`/fleet/admin/shipments/free?${query}`, { credentials: "same-origin" });
        const answer = response.ok ? await response.json() : { known: false };
        if (mine !== turn) {
            return;
        }
        for (const name of names) {
            const select = field(name);
            let taken = "";
            for (const option of select.options) {
                if (!option.value) {
                    continue;
                }
                if (!words.has(option)) {
                    words.set(option, option.textContent);
                }
                const why = answer.known && answer.busy[name][option.value];
                option.textContent = words.get(option) + (why ? ` (${why})` : "");
                option.disabled = (Boolean(why) || !answer.known) && !option.selected;   // the times come first
                if (why && option.selected) {
                    taken = `${words.get(option)} is ${why} at this time. Choose another one.`;
                }
            }
            let note = select.parentElement.querySelector(".foa-taken");
            if (!note) {
                note = node("div", "foa-taken");
                note.setAttribute("role", "alert");
                select.after(note);
            }
            const wish = name === "wished_driver_id";   // only a wish, so it never stops the form
            note.textContent = answer.known ? (wish && taken ? "This driver is not free at this time." : taken) : "Choose the times first.";
            select.setCustomValidity(wish ? "" : taken);
        }
    };
    for (const name of [...names, "scheduled_start", "expected_delivery", ...(booking ? ["vehicle_type"] : [])]) {
        field(name).addEventListener("change", () => look().catch(() => {}));
    }
    look().catch(() => {});
}

/** Roles: a switch turns on what it needs, and turning that off turns the switch off again. The server checks the same. */
function linkSwitches(box) {
    const needs = JSON.parse(box.dataset.foaNeeds);
    const field = (key) => document.querySelector(`.foa-form [name="can_${key}"]`);
    const follow = (key) => {
        const on = field(key).checked;
        const others = on ? needs[key] : Object.keys(needs).filter((k) => needs[k].includes(key));
        for (const other of others) {
            if (field(other) && field(other).checked !== on) {
                field(other).checked = on;
                follow(other);
            }
        }
    };
    Object.keys(needs).forEach((key) => field(key)?.addEventListener("change", () => follow(key)));
}

/** One message, written the same way as the page does it. */
function sayLine(box, l) {
    box.querySelector(".foa-chat-none")?.remove();
    if ([...box.querySelectorAll("[data-day]")].at(-1)?.dataset.day !== l.day) {
        const day = node("p", "foa-chat-day", l.day);
        day.dataset.day = l.day;
        box.append(day);
    }
    const line = node("div", `foa-say${l.mine ? " foa-say-mine" : ""}${l.news ? " foa-say-news" : ""}`);
    const small = node("small");
    if (!l.mine) {
        small.append(node("b", "", l.name), " ");
    }
    small.append(l.time);
    line.append(small, node("p", "", l.text));
    box.append(line);
}

function talk(room) {
    const box = room.querySelector("[data-foa-chat-lines]");
    const form = room.querySelector("[data-foa-chat-form]");
    const field = form.elements.text;
    let last = Number(room.dataset.last || 0), busy = false;
    const add = (lines) => {
        const low = box.scrollHeight - box.scrollTop - box.clientHeight < 80;
        for (const l of lines) {
            if (l.id > last) {
                last = l.id;
                sayLine(box, l);
            }
        }
        if (low) {
            box.scrollTop = box.scrollHeight;
        }
    };
    const look = async () => {
        if (busy) {
            return;
        }
        busy = true;
        try {
            const response = await fetch(`/fleet/chat/${room.dataset.foaChat}/lines?after=${last}`, { credentials: "same-origin" });
            if (response.ok) {
                add(await response.json());
            }
        } finally {
            busy = false;
        }
    };
    const grow = () => {
        field.style.height = "auto";
        field.style.height = `${Math.min(field.scrollHeight + 2, 160)}px`;
    };
    box.scrollTop = box.scrollHeight;
    field.addEventListener("input", grow);
    field.addEventListener("keydown", (ev) => {
        if (ev.key === "Enter" && !ev.shiftKey && !ev.isComposing && window.matchMedia("(pointer: fine)").matches) {
            ev.preventDefault();
            form.requestSubmit();
        }
    });
    form.addEventListener("submit", async (ev) => {
        ev.preventDefault();
        ev.stopPropagation();
        const button = form.querySelector("[type=submit]");
        if (button.disabled || !field.value.trim()) {
            return;
        }
        button.disabled = true;
        const data = new FormData(form);
        data.set("inline", "1");
        try {
            const response = await fetch(form.action, { method: "POST", body: data, credentials: "same-origin" });
            const answer = await response.json();
            if (answer.error) {
                toast("danger", answer.error);
            } else {
                field.value = "";
                grow();
                while (busy) {
                    await new Promise((done) => setTimeout(done, 50));
                }
                await look();
                box.scrollTop = box.scrollHeight;
            }
        } catch {
            toast("danger", "The message was not sent. Check your connection and try again.");
        }
        button.disabled = false;
        field.focus();
    });
    setInterval(() => !document.hidden && look().catch(() => {}), 4000);
}

/** The numbers on the bell, in the menu and next to conversations. */
async function refreshCounts() {
    const bell = document.querySelector("[data-foa-bell-count]");
    if (!bell) {
        return;
    }
    const response = await fetch("/fleet/bell/count", { credentials: "same-origin" });
    if (!response.ok || !(response.headers.get("content-type") || "").includes("json")) {
        return;
    }
    const found = await response.json();
    const put = (el, number, text) => {
        el.textContent = text ?? number;
        el.hidden = !number;
    };
    put(bell, found.bell, found.bell > 99 ? "99+" : found.bell);
    bell.parentElement.setAttribute("aria-label", `News: ${found.bell} new`);
    document.querySelectorAll("[data-foa-unread]").forEach((el) => put(el, found.total));
    document.querySelectorAll("[data-foa-waiting]").forEach((el) => put(el, found.waiting));
    const open = document.querySelector("[data-foa-chat]")?.dataset.foaChat;
    document.querySelectorAll("[data-foa-chat-new]").forEach((el) => put(el, el.dataset.foaChatNew === open ? 0 : found.chats[el.dataset.foaChatNew] || 0));
}

function ringBell(box) {
    const panel = box.querySelector("[data-foa-bell-panel]");
    box.addEventListener("show.bs.dropdown", async () => {
        if (!panel.children.length) {
            panel.replaceChildren(node("p", "foa-news-none", "Loading…"));
        }
        try {
            const response = await fetch("/fleet/bell", { credentials: "same-origin" });
            if (!response.ok || response.redirected) {
                throw new Error("no answer");
            }
            panel.innerHTML = await response.text();
            await refreshCounts();
        } catch {
            panel.replaceChildren(node("p", "foa-news-none", "This did not load. Please try again."));
        }
    });
    setInterval(() => !document.hidden && refreshCounts().catch(() => {}), 20000);
}

/** Results appear while typing. Enter opens the page with all of them. */
function findAsYouType(form) {
    const field = form.elements.q;
    const panel = form.querySelector("[data-foa-found]");
    let timer = null, round = 0;
    const hide = () => {
        round += 1;
        clearTimeout(timer);
        panel.hidden = true;
    };
    const look = async () => {
        const mine = ++round;
        try {
            const response = await fetch(`/fleet/search?inline=1&q=${encodeURIComponent(field.value.trim())}`, { credentials: "same-origin" });
            const text = response.ok && !response.redirected ? await response.text() : "";
            if (mine === round && text) {
                panel.innerHTML = text;
                panel.hidden = false;
            }
        } catch {
            // Enter still works
        }
    };
    field.addEventListener("input", () => {
        clearTimeout(timer);
        if (field.value.trim().length < 2) {
            hide();
        } else {
            timer = setTimeout(look, 250);
        }
    });
    form.addEventListener("keydown", (ev) => {
        if (ev.key === "Escape") {
            hide();
            field.focus();
        }
        if ((ev.key === "ArrowDown" || ev.key === "ArrowUp") && !panel.hidden) {
            const all = [field, ...panel.querySelectorAll("a")];
            const next = all[all.indexOf(document.activeElement) + (ev.key === "ArrowDown" ? 1 : -1)];
            ev.preventDefault();
            next?.focus();
        }
    });
    form.addEventListener("focusout", (ev) => ev.relatedTarget && !form.contains(ev.relatedTarget) && hide());
    document.addEventListener("click", (ev) => !form.contains(ev.target) && hide());
    document.addEventListener("keydown", (ev) => {
        if (ev.key === "/" && !ev.ctrlKey && !ev.metaKey && !ev.altKey && !ev.target.closest("input, textarea, select, [contenteditable], dialog")) {
            ev.preventDefault();
            field.focus();
        }
    });
}

/** A chosen photo is shown at once, before it is saved. */
function showPhoto(input) {
    const [file] = input.files;
    const pic = input.closest("[data-foa-upload]").querySelector(".foa-pic");
    if (file) {
        const img = document.createElement("img");
        img.alt = "";
        img.src = URL.createObjectURL(file);
        const person = /foa-(tone|person)/.test(pic.className);
        pic.className = "foa-pic foa-pic-big foa-photo" + (person ? " foa-person" : "");
        pic.replaceChildren(img);
    }
}

function init() {
    document.querySelectorAll(".foa-toast").forEach(leaveSoon);
    document.querySelectorAll("[data-foa-pick]").forEach(pickPlace);
    document.querySelectorAll("[data-foa-live]").forEach(liveMap);
    document.querySelectorAll("form[data-foa-free]").forEach(watchFree);
    document.querySelectorAll("[data-foa-needs]").forEach(linkSwitches);
    document.querySelectorAll("[data-foa-chat]").forEach(talk);
    document.querySelectorAll("[data-foa-bell]").forEach(ringBell);
    document.querySelectorAll("[data-foa-find]").forEach(findAsYouType);
    showOnly(document);
}
if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
} else {
    init();
}
