/** @odoo-module **/
/*
 * A small map: square picture tiles, a line and a few markers. Drag, wheel, pinch, buttons and
 * arrow keys move it. Written for this module, so nothing is loaded from another website except
 * the map pictures themselves.
 */
const TILE = 256;
const MIN_ZOOM = 2;
const MAX_ZOOM = 18;
const SVG = "http://www.w3.org/2000/svg";

/** Position in map pixels at a zoom level (Web Mercator, as used by OpenStreetMap tiles). */
export function project(lat, lng, zoom) {
    const size = TILE * 2 ** zoom;
    const sin = Math.sin((Math.max(-85, Math.min(85, lat)) * Math.PI) / 180);
    return {
        x: ((lng + 180) / 360) * size,
        y: (0.5 - Math.log((1 + sin) / (1 - sin)) / (4 * Math.PI)) * size,
    };
}

export function unproject(x, y, zoom) {
    const size = TILE * 2 ** zoom;
    const n = Math.PI - (2 * Math.PI * y) / size;
    return { lat: (180 / Math.PI) * Math.atan(Math.sinh(n)), lng: (x / size) * 360 - 180 };
}

export class SlippyMap {
    /**
     * @param {HTMLElement} el
     * @param {{tiles: {url: string, credit: string}, onClick?: Function}} options
     */
    constructor(el, { tiles, onClick }) {
        this.el = el;
        this.tiles = tiles;
        this.onClick = onClick;
        this.zoom = 7;
        this.center = { lat: 28.2, lng: 84.1 };
        this.markers = [];
        this.shown = new Map();
        this.still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
        this.lines = [];
        this.images = new Map();
        this.pointers = new Map();
        el.classList.add("fo-map");
        el.tabIndex = 0;
        el.setAttribute("role", "application");
        if (!el.getAttribute("aria-label")) {
            el.setAttribute("aria-label", "Map. Move with the arrow keys, zoom with plus and minus.");
        }
        el.replaceChildren();
        this.tileLayer = this.add("div", "fo-map-tiles");
        this.svg = document.createElementNS(SVG, "svg");
        this.svg.classList.add("fo-map-lines");
        el.append(this.svg);
        this.markerLayer = this.add("div", "fo-map-markers");
        const zoomBox = this.add("div", "fo-map-zoom");
        for (const [text, label, step] of [["+", "Zoom in", 1], ["\u2212", "Zoom out", -1]]) {
            const button = document.createElement("button");
            button.type = "button";
            button.textContent = text;
            button.setAttribute("aria-label", label);
            button.addEventListener("click", (ev) => {
                ev.stopPropagation();
                this.zoomTo(this.zoom + step);
            });
            zoomBox.append(button);
        }
        this.add("div", "fo-map-credit").textContent = tiles.credit;
        this.listen();
        this.observer = new ResizeObserver(() => this.onResize());
        this.observer.observe(el);
    }

    add(tag, cls) {
        const node = document.createElement(tag);
        node.className = cls;
        this.el.append(node);
        return node;
    }

    destroy() {
        this.observer.disconnect();
        this.stop.abort();
        this.el.replaceChildren();
    }

    listen() {
        this.stop = new AbortController();
        const opts = { signal: this.stop.signal };
        const el = this.el;
        el.addEventListener("pointerdown", (ev) => {
            if (ev.target.closest("button, a, .fo-map-popup")) {
                return;
            }
            this.pointers.set(ev.pointerId, { x: ev.clientX, y: ev.clientY });
            if (this.pointers.size === 1) {
                this.moved = 0;
            }
            this.pinch = null;
            el.setPointerCapture(ev.pointerId);
        }, opts);
        el.addEventListener("pointermove", (ev) => {
            const last = this.pointers.get(ev.pointerId);
            if (!last) {
                return;
            }
            this.pointers.set(ev.pointerId, { x: ev.clientX, y: ev.clientY });
            if (this.pointers.size === 1) {
                const dx = ev.clientX - last.x;
                const dy = ev.clientY - last.y;
                this.moved += Math.abs(dx) + Math.abs(dy);
                this.pan(-dx, -dy);
            } else if (this.pointers.size === 2) {
                this.moved = 99;
                const [a, b] = [...this.pointers.values()];
                const distance = Math.hypot(a.x - b.x, a.y - b.y);
                if (!this.pinch) {
                    this.pinch = distance;
                } else if (distance > this.pinch * 1.5 || distance < this.pinch / 1.5) {
                    this.zoomTo(this.zoom + (distance > this.pinch ? 1 : -1), this.local((a.x + b.x) / 2, (a.y + b.y) / 2));
                    this.pinch = distance;
                }
            }
        }, opts);
        const up = (ev) => {
            if (!this.pointers.delete(ev.pointerId) || ev.type !== "pointerup") {
                return;
            }
            if (this.moved < 6 && !this.pointers.size && this.onClick && !ev.target.closest(".fo-map-pin")) {
                const p = this.local(ev.clientX, ev.clientY);
                this.onClick(this.at(p.x, p.y));
            }
        };
        el.addEventListener("pointerup", up, opts);
        el.addEventListener("pointercancel", up, opts);
        el.addEventListener("wheel", (ev) => {
            ev.preventDefault();
            this.wheel = (this.wheel || 0) + ev.deltaY;
            if (Math.abs(this.wheel) > 60) {
                this.zoomTo(this.zoom - Math.sign(this.wheel), this.local(ev.clientX, ev.clientY));
                this.wheel = 0;
            }
        }, { ...opts, passive: false });
        el.addEventListener("keydown", (ev) => {
            const step = { ArrowLeft: [-80, 0], ArrowRight: [80, 0], ArrowUp: [0, -80], ArrowDown: [0, 80] }[ev.key];
            if (step) {
                this.pan(...step);
            } else if (ev.key === "+" || ev.key === "=") {
                this.zoomTo(this.zoom + 1);
            } else if (ev.key === "-") {
                this.zoomTo(this.zoom - 1);
            } else {
                return;
            }
            ev.preventDefault();
        }, opts);
    }

    local(clientX, clientY) {
        const box = this.el.getBoundingClientRect();
        return { x: clientX - box.left, y: clientY - box.top };
    }

    get size() {
        return { w: this.el.clientWidth, h: this.el.clientHeight };
    }

    /** Position under a point of the map element. */
    at(x, y) {
        const c = project(this.center.lat, this.center.lng, this.zoom);
        const { w, h } = this.size;
        return unproject(c.x + x - w / 2, c.y + y - h / 2, this.zoom);
    }

    pan(dx, dy) {
        const { w, h } = this.size;
        this.center = this.at(w / 2 + dx, h / 2 + dy);
        this.draw();
    }

    zoomTo(zoom, point) {
        const next = Math.max(MIN_ZOOM, Math.min(MAX_ZOOM, zoom));
        if (next === this.zoom) {
            return;
        }
        const { w, h } = this.size;
        const p = point || { x: w / 2, y: h / 2 };
        const keep = this.at(p.x, p.y);
        const target = project(keep.lat, keep.lng, next);
        this.zoom = next;
        this.center = unproject(target.x - p.x + w / 2, target.y - p.y + h / 2, next);
        this.draw();
    }

    setView(lat, lng, zoom) {
        this.center = { lat, lng };
        this.zoom = zoom;
        this.draw();
    }

    /** Show all points. Waits for the element to get a size when it is still hidden. */
    fit(points) {
        this.wanted = points;
        const { w, h } = this.size;
        if (!points.length || !w || !h) {
            return;
        }
        this.wanted = null;
        const lats = points.map((p) => p[0]);
        const lngs = points.map((p) => p[1]);
        const box = [Math.min(...lats), Math.max(...lats), Math.min(...lngs), Math.max(...lngs)];
        let zoom = 15;
        for (; zoom > MIN_ZOOM; zoom--) {
            const a = project(box[1], box[2], zoom);
            const b = project(box[0], box[3], zoom);
            if (b.x - a.x <= w - 90 && b.y - a.y <= h - 90) {
                break;
            }
        }
        const a = project(box[1], box[2], zoom);
        const b = project(box[0], box[3], zoom);
        this.zoom = zoom;
        this.center = unproject((a.x + b.x) / 2, (a.y + b.y) / 2, zoom);
        this.draw();
    }

    onResize() {
        if (this.wanted) {
            this.fit(this.wanted);
        } else {
            this.draw();
        }
    }

    /** @param {{lat, lng, text?, title?, label?, cls?, onClick?}[]} markers */
    setMarkers(markers) {
        this.markerLayer.replaceChildren();
        this.markers = markers.map((m) => {
            const node = document.createElement(m.onClick ? "button" : "div");
            if (m.onClick) {
                node.type = "button";
                node.addEventListener("click", m.onClick);
            }
            node.className = "fo-map-pin " + (m.cls || "");
            node.title = m.title || "";
            const text = document.createElement("span");
            text.textContent = m.text || "";
            node.append(text);
            if (m.label) {
                const label = document.createElement("em");
                label.textContent = m.label;
                node.append(label);
            }
            this.markerLayer.append(node);
            // something with a key drives to its new place instead of jumping there
            const before = m.key && this.shown.get(m.key);
            const from = before && !this.still ? before : null;
            return { ...m, node, from, begin: performance.now() };
        });
        this.draw();
    }

    /** Where a marker is right now, while it is on its way. */
    placeOf(m) {
        const part = m.from ? Math.min(1, (performance.now() - m.begin) / (m.glide || 1000)) : 1;
        this.moving = this.moving || part < 1;
        const at = part < 1 ? { lat: m.from.lat + (m.lat - m.from.lat) * part, lng: m.from.lng + (m.lng - m.from.lng) * part } : { lat: m.lat, lng: m.lng };
        if (m.key) {
            this.shown.set(m.key, at);
        }
        return at;
    }

    /** @param {{points: number[][], cls?: string}[]} lines */
    setLines(lines) {
        this.svg.replaceChildren();
        this.lines = lines.filter((l) => l.points.length > 1).map((l) => {
            const node = document.createElementNS(SVG, "polyline");
            node.setAttribute("class", "fo-map-line " + (l.cls || ""));
            this.svg.append(node);
            return { ...l, node };
        });
        this.draw();
    }

    draw() {
        if (!this.frame) {
            this.frame = requestAnimationFrame(() => {
                this.frame = null;
                this.render();
            });
        }
    }

    render() {
        const { w, h } = this.size;
        if (!w || !h) {
            return;
        }
        const z = this.zoom;
        const c = project(this.center.lat, this.center.lng, z);
        const left = c.x - w / 2;
        const top = c.y - h / 2;
        const count = 2 ** z;
        const used = new Set();
        for (let x = Math.floor(left / TILE); x * TILE < left + w; x++) {
            for (let y = Math.max(0, Math.floor(top / TILE)); y * TILE < top + h && y < count; y++) {
                const key = z + "/" + x + "/" + y;
                used.add(key);
                let img = this.images.get(key);
                if (!img) {
                    img = document.createElement("img");
                    img.alt = "";
                    img.draggable = false;
                    img.referrerPolicy = "strict-origin-when-cross-origin";
                    img.addEventListener("load", () => img.classList.add("ready"));
                    img.src = this.tiles.url.replace("{z}", z).replace("{x}", ((x % count) + count) % count).replace("{y}", y);
                    this.images.set(key, img);
                    this.tileLayer.append(img);
                }
                img.style.transform = `translate(${Math.round(x * TILE - left)}px, ${Math.round(y * TILE - top)}px)`;
            }
        }
        for (const [key, img] of this.images) {
            if (!used.has(key)) {
                img.remove();
                this.images.delete(key);
            }
        }
        const spot = (lat, lng) => {
            const p = project(lat, lng, z);
            return [Math.round((p.x - left) * 10) / 10, Math.round((p.y - top) * 10) / 10];
        };
        this.moving = false;
        for (const m of this.markers) {
            const at = this.placeOf(m);
            const [x, y] = spot(at.lat, at.lng);
            m.node.style.transform = `translate(${x}px, ${y}px)`;
        }
        for (const l of this.lines) {
            l.node.setAttribute("points", l.points.map((p) => spot(p[0], p[1]).join(",")).join(" "));
        }
        if (this.moving) {
            this.draw();
        }
    }
}

/** Draw what fleetops.shipment._map_data() returns. */
export function showTrip(map, data, refit = true) {
    const markers = data.stops.map((s) => ({
        lat: s.lat, lng: s.lng, text: String(s.n), title: s.n + ". " + s.name,
        cls: "fo-pin-" + s.kind + (s.state === "done" ? " fo-pin-done" : ""),
    }));
    if (data.vehicle) {
        markers.push({ lat: data.vehicle.lat, lng: data.vehicle.lng, cls: "fo-pin-vehicle", key: "vehicle", glide: 8000,
            title: data.vehicle.name + " (" + data.vehicle.seen + ")" });
    }
    map.setLines([{ points: data.line || [] }, { points: data.trail || [], cls: "fo-line-trail" }]);
    map.setMarkers(markers);
    if (refit) {
        map.fit([...markers.map((m) => [m.lat, m.lng]), ...(data.line || []), ...(data.trail || [])]);
    }
}
