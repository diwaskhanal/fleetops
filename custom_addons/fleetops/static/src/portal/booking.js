/** @odoo-module **/
import { SlippyMap, showTrip } from "@fleetops/map/slippy_map";

const MAX_STOPS = 10;
const NEW_PLACE = "new";

/** Same calculation as fleetops.proof.config._price_parts(); the server always has the last word. */
export function estimate(price, { vehicleType, weight, distance, start, end }) {
    const hours = (new Date(end) - new Date(start)) / 3600000;
    const rate = price.rates[vehicleType];
    if (!rate || !(hours > 0) || !(weight > 0)) {
        return null;
    }
    const days = Math.floor(hours / 24);
    const extra = Math.round((hours - days * 24) * 100) / 100;
    const fuel = rate.fuel_efficiency ? (distance / rate.fuel_efficiency) * price.fuel : 0;
    const time = days * rate.daily_rate + extra * rate.hourly_rate;
    const tier = price.tiers.find(([minDays]) => days >= minDays);
    return fuel + time * (1 - (tier ? tier[1] : 0)) + weight * price.handling;
}

const num = (value) => parseFloat(value) || 0;
const pad = (n) => String(n).padStart(2, "0");

function el(tag, cls, text) {
    const node = document.createElement(tag);
    if (cls) {
        node.className = cls;
    }
    if (text) {
        node.textContent = text;
    }
    return node;
}

class BookingForm {
    constructor(form) {
        this.form = form;
        this.config = JSON.parse(form.dataset.config);
        this.places = this.config.locations;
        this.field = Object.fromEntries(
            ["start", "end", "vt", "pref", "weight", "dist", "stops", "origin", "dest"].map((k) => [k, document.getElementById("f_" + k)])
        );
        const prefill = this.config.prefill;
        for (const [key, value] of Object.entries(prefill)) {
            const input = form.elements[key];
            if (input?.type === "checkbox") {
                input.checked = Boolean(value);
            } else if (input && value !== "") {
                input.value = value;
            }
        }
        this.wantedVehicle = prefill.preferred_vehicle_id || "";
        this.freeVehicles = null;
        try {
            this.stops = JSON.parse(prefill.stops_json || "[]");
        } catch {
            this.stops = [];
        }
        if (!this.stops.length) {
            this.stops = [this.blank("pickup"), this.blank("dropoff")];
        }
        this.listen();
        this.setEarliest();
        this.showHint();
        this.renderStops();
        this.sync();
        this.loadVehicles();
        this.measure();
    }

    blank(kind) {
        return { kind, location_id: "", weight: "", boxes: "", leg_km: "", note: "", from_no: "" };
    }

    place(id) {
        return this.places.find((p) => String(p.id) === String(id));
    }

    listen() {
        const { start, end, vt } = this.field;
        start.addEventListener("change", () => {
            this.setEarliest();
            this.onDates();
        });
        end.addEventListener("change", () => this.onDates());
        vt.addEventListener("change", () => {
            this.showHint();
            this.onDates();
        });
        document.getElementById("add_stop").addEventListener("click", () => {
            if (this.stops.length < MAX_STOPS) {
                this.stops.push(this.blank("dropoff"));
                this.renderStops();
                this.sync();
            }
        });
    }

    onDates() {
        this.showPrice();
        this.loadVehicles();
    }

    setEarliest() {
        const d = new Date();
        const now = `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
        this.field.start.min = now;
        this.field.end.min = this.field.start.value || now;
    }

    get vehicleOption() {
        return this.field.vt.selectedOptions[0];
    }

    showHint() {
        document.getElementById("cap_hint").textContent = this.vehicleOption?.dataset.hint || "";
    }

    showPrice() {
        const total = estimate(this.config.price, {
            vehicleType: this.field.vt.value, weight: num(this.field.weight.value), distance: num(this.field.dist.value),
            start: this.field.start.value, end: this.field.end.value,
        });
        const { symbol, before } = this.config.price;
        const box = document.getElementById("cost_value");
        if (total === null) {
            box.textContent = "\u2014";
            return;
        }
        const text = total.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
        box.textContent = before ? `${symbol} ${text}` : `${text} ${symbol}`;
    }

    // ---------------- free vehicles ----------------
    loadVehicles() {
        const { start, end, vt } = this.field;
        const hint = document.getElementById("pref_hint");
        clearTimeout(this.vehicleTimer);
        const known = Boolean(start.value && end.value);
        const ready = known && new Date(start.value) < new Date(end.value);
        end.setCustomValidity(known && !ready ? "This must be after the start." : "");
        // The times decide what is free, so they come first
        vt.disabled = this.field.pref.disabled = !ready;
        if (!ready) {
            this.freeVehicles = null;
            hint.textContent = known ? "\"Until\" must be after \"From\"." : "Choose the times first. Then you see which vehicles are free.";
            this.showFree();
            return;
        }
        this.vehicleTimer = setTimeout(async () => {
            const query = new URLSearchParams({ vehicle_type: vt.value, scheduled_start: start.value, expected_delivery: end.value });
            try {
                const turn = (this.turn = (this.turn || 0) + 1);
                const data = await (await fetch("/fleet/my/availability?" + query, { credentials: "same-origin" })).json();
                if (turn !== this.turn) {
                    return;
                }
                this.freeVehicles = data.vehicles || [];
                const lost = this.fillVehicles(this.freeVehicles, data.taken || []);
                hint.textContent = lost ? `${lost} is not free at these times. Choose another one or other times.` : this.freeVehicles.length
                    ? "Vehicles that are already booked at your times cannot be chosen."
                    : "No vehicle of this type is free on your dates. A manager will look at your request.";
                this.showFree();
            } catch {
                hint.textContent = "Could not load the free vehicles.";
            }
        }, 400);
    }

    /** Fills the list. Gives back the name of the chosen vehicle when it is no longer free. */
    fillVehicles(vehicles, taken) {
        const select = this.field.pref;
        const keep = select.value || this.wantedVehicle;
        const before = select.value ? select.selectedOptions[0].dataset.name : "";
        select.length = 1;
        for (const v of vehicles) {
            const option = new Option(`${v.name} (up to ${v.capacity} kg)`, v.id);
            option.dataset.name = v.name;
            option.selected = String(v.id) === String(keep);
            select.add(option);
        }
        for (const v of taken) {
            const option = new Option(`${v.name} (${v.why})`, "");
            option.disabled = true;
            select.add(option);
        }
        this.wantedVehicle = "";
        return select.value ? "" : taken.some((v) => v.name === before) ? before : "";
    }

    showFree() {
        const box = document.getElementById("avail_msg");
        const name = (this.vehicleOption?.text || "vehicle").trim().toLowerCase();
        const weight = num(this.field.weight.value);
        const max = num(this.vehicleOption?.dataset.max);
        let text = "";
        let good = false;
        if (max && weight > max) {
            text = `Too heavy: our largest ${name} carries up to ${max} kg.`;
        } else if (this.freeVehicles && !this.freeVehicles.length) {
            text = `No ${name} is free on these dates. Try other dates or another vehicle type.`;
        } else if (this.freeVehicles && weight && !this.freeVehicles.some((v) => (v.capacity || 0) >= weight)) {
            text = `No free ${name} can carry ${weight} kg on these dates.`;
        } else if (this.freeVehicles) {
            text = `${this.freeVehicles.length} ${name}${this.freeVehicles.length === 1 ? " is" : "s are"} free on your dates.`;
            good = true;
        }
        box.className = "form-text fw-semibold mt-1 " + (good ? "text-success" : "text-danger");
        box.textContent = text;
    }

    // ---------------- stops ----------------
    linkCargo() {
        let lastPickup = 0;
        this.stops.forEach((s, i) => {
            if (s.kind === "pickup") {
                lastPickup = i + 1;
                s.from_no = "";
                return;
            }
            const n = parseInt(s.from_no, 10) || 0;
            if (!(n >= 1 && n <= i && this.stops[n - 1].kind === "pickup")) {
                s.from_no = lastPickup || "";
            }
        });
    }

    sync() {
        this.linkCargo();
        const problems = [];
        let picked = 0;
        let dropped = 0;
        let distance = 0;
        this.stops.forEach((s, i) => {
            const weight = num(s.weight);
            distance += i ? num(s.leg_km) : 0;
            if (s.kind === "dropoff") {
                dropped += weight;
                return;
            }
            picked += weight;
            const out = this.stops.filter((d) => d.kind === "dropoff" && Number(d.from_no) === i + 1).reduce((sum, d) => sum + num(d.weight), 0);
            if (Math.abs(weight - out) > 0.01) {
                problems.push(`Stop ${i + 1} picks up ${weight} kg but its drop-offs add up to ${out} kg`);
            }
        });
        distance = Math.round(distance * 10) / 10;
        this.field.stops.value = JSON.stringify(this.stops);
        this.field.origin.value = this.stops[0].location_id;
        this.field.dest.value = this.stops[this.stops.length - 1].location_id;
        this.field.weight.value = picked || "";
        this.field.dist.value = distance || "";
        const box = document.getElementById("stops_total");
        const text = `Pickup ${picked} kg \u00b7 Drop-off ${dropped} kg \u00b7 Distance ${distance} km`;
        box.className = "small fw-semibold mt-2 " + (problems.length ? "text-danger" : "text-muted");
        box.textContent = problems.length ? `${text}. ${problems.join("; ")}.` : text;
        this.showPrice();
        this.showFree();
    }

    /** All places on the map: ask the server for the distances and draw the route. */
    async measure() {
        const route = this.stops.map((s) => this.place(s.location_id));
        this.mapped = route.every((p) => p && p.mapped);
        this.drawRoute(route.filter((p) => p && p.mapped));
        if (!this.mapped) {
            this.renderStops();
            return;
        }
        const key = route.map((p) => p.id).join(",");
        this.lastRoute = key;
        try {
            const data = await (await fetch("/fleet/my/distance?places=" + key, { credentials: "same-origin" })).json();
            if (this.lastRoute !== key || data.legs.length !== this.stops.length - 1) {
                return;
            }
            this.stops.forEach((s, i) => (s.leg_km = i ? data.legs[i - 1] : ""));
            this.drawRoute(route, data.line);
        } catch {
            this.mapped = false;
        }
        this.renderStops();
        this.sync();
    }

    drawRoute(route, line) {
        const box = document.getElementById("route_map_box");
        box.classList.toggle("d-none", !route.length);
        if (!route.length) {
            return;
        }
        this.map = this.map || new SlippyMap(document.getElementById("route_map"), { tiles: this.config.tiles });
        const stops = this.stops.map((s, i) => ({ s, i, p: this.place(s.location_id) })).filter((x) => x.p && x.p.mapped)
            .map(({ s, i, p }) => ({ n: i + 1, kind: s.kind, name: p.name, lat: p.lat, lng: p.lng }));
        showTrip(this.map, { stops, line: line || stops.map((s) => [s.lat, s.lng]) });
    }

    input(label, value, step, onInput, readonly) {
        const wrap = el("div", "col");
        const input = el("input", "form-control form-control-sm");
        const id = "s" + Math.random().toString(36).slice(2);
        const caption = el("label", "small text-muted", label);
        caption.htmlFor = input.id = id;
        Object.assign(input, { type: "number", inputMode: "decimal", step, min: "0", value, readOnly: Boolean(readonly) });
        input.addEventListener("input", () => {
            onInput(input.value);
            this.sync();
        });
        wrap.append(caption, input);
        return wrap;
    }

    renderStops() {
        const box = document.getElementById("stops_box");
        box.replaceChildren(...this.stops.map((s, i) => this.stopCard(s, i)));
        document.getElementById("add_stop").disabled = this.stops.length >= MAX_STOPS;
    }

    stopCard(s, i) {
        const card = el("div", "fo-stopcard fo-stopcard-" + s.kind);
        const head = el("div", "d-flex justify-content-between align-items-center mb-2");
        head.append(el("span", "fw-semibold", "Stop " + (i + 1)));
        if (this.stops.length > 2) {
            const remove = el("button", "btn btn-sm btn-outline-secondary", "Remove");
            remove.type = "button";
            remove.setAttribute("aria-label", "Remove stop " + (i + 1));
            remove.addEventListener("click", () => {
                for (const other of this.stops) {
                    const n = parseInt(other.from_no, 10) || 0;
                    other.from_no = n === i + 1 ? "" : n > i + 1 ? n - 1 : other.from_no;
                }
                this.stops.splice(i, 1);
                this.renderStops();
                this.sync();
                this.measure();
            });
            head.append(remove);
        }

        const first = el("div", "row g-2 mb-2");
        const kindBox = el("div", "col-4");
        const kind = el("select", "form-select form-select-sm");
        kind.setAttribute("aria-label", "Pickup or drop-off");
        kind.add(new Option("Pickup", "pickup", false, s.kind === "pickup"));
        kind.add(new Option("Drop-off", "dropoff", false, s.kind === "dropoff"));
        kind.addEventListener("change", () => {
            s.kind = kind.value;
            this.sync();
            this.renderStops();
        });
        kindBox.append(kind);
        const placeBox = el("div", "col");
        const select = el("select", "form-select form-select-sm");
        select.setAttribute("aria-label", "Place of stop " + (i + 1));
        select.add(new Option("Choose a place\u2026", ""));
        select.add(new Option("+ Add a new place on the map", NEW_PLACE));
        const groups = [["My places", this.places.filter((p) => p.mine)], ["Places", this.places.filter((p) => !p.mine)]];
        for (const [label, places] of groups.filter((g) => g[1].length)) {
            const group = el("optgroup");
            group.label = label;
            places.forEach((p) => group.append(new Option(p.name, p.id, false, String(p.id) === String(s.location_id))));
            select.append(group);
        }
        select.addEventListener("change", () => {
            if (select.value === NEW_PLACE) {
                select.value = s.location_id;
                this.openPlace(s);
                return;
            }
            s.location_id = select.value;
            this.sync();
            this.measure();
        });
        placeBox.append(select);
        first.append(kindBox, placeBox);
        card.append(head, first);

        const pickups = this.stops.map((p, n) => ({ p, n: n + 1 })).filter(({ p, n }) => p.kind === "pickup" && n <= i);
        if (s.kind === "dropoff" && pickups.length > 1) {
            const row = el("div", "mb-2");
            const from = el("select", "form-select form-select-sm");
            from.setAttribute("aria-label", "Cargo comes from");
            for (const { p, n } of pickups) {
                const name = this.place(p.location_id)?.name;
                from.add(new Option(`Stop ${n}${name ? ", " + name : ""}`, n, false, Number(s.from_no) === n));
            }
            from.addEventListener("change", () => {
                s.from_no = parseInt(from.value, 10);
                this.sync();
            });
            row.append(el("div", "small text-muted", "Cargo comes from"), from);
            card.append(row);
        }

        const second = el("div", "row g-2 mb-2");
        second.append(
            this.input("Weight (kg)", s.weight, "0.01", (v) => (s.weight = v)),
            this.input("Boxes", s.boxes, "1", (v) => (s.boxes = v))
        );
        if (i) {
            second.append(this.input("km from last stop", s.leg_km, "0.1", (v) => (s.leg_km = v), this.mapped));
        }
        const note = el("input", "form-control form-control-sm");
        Object.assign(note, { type: "text", maxLength: 200, value: s.note, placeholder: "Note for the driver (gate, fragile\u2026)" });
        note.setAttribute("aria-label", "Note for the driver");
        note.addEventListener("input", () => {
            s.note = note.value;
            this.sync();
        });
        card.append(second, note);
        return card;
    }

    // ---------------- add a place ----------------
    openPlace(stop) {
        const dialog = document.getElementById("place_dialog");
        const form = document.getElementById("place_form");
        const error = document.getElementById("place_error");
        form.reset();
        this.pin = null;
        error.classList.add("d-none");
        dialog.showModal();
        const setPin = (pin) => {
            this.pin = pin;
            this.pinMap.setMarkers([{ ...pin, title: "New place" }]);
        };
        if (!this.pinMap) {
            this.pinMap = new SlippyMap(document.getElementById("place_map"), { tiles: this.config.tiles, onClick: (p) => this.setPin(p) });
            document.getElementById("place_close").addEventListener("click", () => dialog.close());
            document.getElementById("place_here").addEventListener("click", () => {
                navigator.geolocation?.getCurrentPosition(
                    (pos) => {
                        this.setPin({ lat: pos.coords.latitude, lng: pos.coords.longitude });
                        this.pinMap.setView(pos.coords.latitude, pos.coords.longitude, 16);
                    },
                    () => this.placeError("Your position is not available. Tap the map instead.")
                );
            });
            form.addEventListener("submit", (ev) => {
                ev.preventDefault();
                this.savePlace(form, dialog);
            });
        }
        this.setPin = setPin;
        this.placeError = (text) => {
            error.textContent = text;
            error.classList.remove("d-none");
        };
        this.placeStop = stop;
        this.pinMap.setMarkers([]);
        const known = this.places.filter((p) => p.mapped).map((p) => [p.lat, p.lng]);
        this.pinMap.fit(known);
    }

    async savePlace(form, dialog) {
        if (!this.pin) {
            this.placeError("Tap the map to show where it is.");
            return;
        }
        const body = new FormData(form);
        body.append("csrf_token", this.config.csrf);
        body.append("lat", this.pin.lat);
        body.append("lng", this.pin.lng);
        let place;
        try {
            place = await (await fetch("/fleet/my/places", { method: "POST", body, credentials: "same-origin" })).json();
        } catch {
            place = { error: "The place could not be saved. Please try again." };
        }
        if (place.error) {
            this.placeError(place.error);
            return;
        }
        this.places.push(place);
        this.placeStop.location_id = place.id;
        dialog.close();
        this.sync();
        this.measure();
    }
}

function init() {
    const form = document.getElementById("booking_form");
    if (form) {
        new BookingForm(form);
    }
}
if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
} else {
    init();
}
