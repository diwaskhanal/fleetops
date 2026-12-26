/** @odoo-module **/
import { Component, onMounted, onWillStart, onWillUnmount, useEffect, useRef, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { standardWidgetProps } from "@web/views/widgets/standard_widget_props";
import { SlippyMap, showTrip } from "@fleetops/map/slippy_map";

/** Route of a shipment or a request, inside its form. */
export class FleetopsTripMap extends Component {
    static template = "fleetops.TripMap";
    static props = { ...standardWidgetProps };

    setup() {
        this.orm = useService("orm");
        this.box = useRef("map");
        this.state = useState({ missing: "", empty: true });
        useEffect(
            () => {
                this.load();
            },
            () => [this.props.record.resId, JSON.stringify(this.props.record.data.route_line || []), this.props.record.data.status]
        );
        onMounted(() => {
            this.timer = setInterval(() => this.props.record.data.status === "in_transit" && this.load(false), 30000);
        });
        onWillUnmount(() => {
            clearInterval(this.timer);
            this.map?.destroy();
        });
    }

    async load(refit = true) {
        const id = this.props.record.resId;
        if (!id) {
            return;
        }
        const data = await this.orm.silent.call(this.props.record.resModel, "get_map_data", [[id]]);
        if (!this.box.el) {
            return;
        }
        this.state.missing = data.missing;
        this.state.empty = !data.stops.length;
        this.map = this.map || new SlippyMap(this.box.el, { tiles: data.tiles });
        showTrip(this.map, data, refit);
    }
}
registry.category("view_widgets").add("fleetops_trip_map", { component: FleetopsTripMap, fieldDependencies: [{ name: "route_line", type: "json" }] });

/** Choose the position of a place by clicking the map. */
export class FleetopsPlacePicker extends Component {
    static template = "fleetops.PlacePicker";
    static props = { ...standardWidgetProps };

    setup() {
        this.orm = useService("orm");
        this.box = useRef("map");
        onWillStart(async () => {
            this.tiles = await this.orm.call("fleetops.location", "get_tiles", []);
        });
        onMounted(() => {
            this.map = new SlippyMap(this.box.el, {
                tiles: this.tiles,
                onClick: ({ lat, lng }) => {
                    if (!this.props.readonly) {
                        this.props.record.update({ lat: Number(lat.toFixed(6)), lng: Number(lng.toFixed(6)) });
                    }
                },
            });
            this.show(true);
        });
        useEffect(() => this.show(false), () => [this.props.record.data.lat, this.props.record.data.lng]);
        onWillUnmount(() => this.map?.destroy());
    }

    show(move) {
        const { lat, lng, name } = this.props.record.data;
        if (!this.map) {
            return;
        }
        this.map.setMarkers(lat || lng ? [{ lat, lng, title: name || "" }] : []);
        if (move && (lat || lng)) {
            this.map.setView(lat, lng, 14);
        }
    }
}
registry.category("view_widgets").add("fleetops_place_picker", { component: FleetopsPlacePicker });

/** All vehicles on one map. */
export class FleetopsLiveMap extends Component {
    static template = "fleetops.LiveMap";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.box = useRef("map");
        this.state = useState({ vehicles: [], selected: null, mode: "", allowed: true, loaded: false });
        onMounted(async () => {
            await this.load(true);
            this.timer = setInterval(() => this.load(false), 20000);
        });
        onWillUnmount(() => {
            clearInterval(this.timer);
            this.gone = true;
            this.map?.destroy();
        });
    }

    async load(refit) {
        const data = await this.orm.silent.call("fleetops.vehicle", "get_live_map", []);
        if (this.gone) {
            return;
        }
        Object.assign(this.state, { vehicles: data.vehicles, mode: data.mode, allowed: data.allowed, loaded: true });
        this.map = this.map || new SlippyMap(this.box.el, { tiles: data.tiles });
        this.show();
        if (refit) {
            this.map.fit(data.vehicles.map((v) => [v.lat, v.lng]));
        }
    }

    show() {
        const chosen = this.state.vehicles.find((v) => v.id === this.state.selected);
        this.map.setLines(chosen ? [{ points: chosen.line }] : []);
        this.map.setMarkers(this.state.vehicles.map((v) => ({
            lat: v.lat, lng: v.lng, title: v.name + ", " + this.seen(v), cls: v.minutes <= 10 ? "fo-pin-vehicle" : "fo-pin-old",
            onClick: () => this.select(v),
        })));
    }

    select(vehicle) {
        this.state.selected = vehicle.id;
        this.map.setView(vehicle.lat, vehicle.lng, Math.max(this.map.zoom, 12));
        this.show();
    }

    seen(v) {
        if (v.minutes <= 10) {
            return "live now";
        }
        if (v.minutes < 60) {
            return "seen " + v.minutes + " min ago";
        }
        const hours = Math.floor(v.minutes / 60);
        return hours < 48 ? "seen " + hours + " h ago" : "seen " + Math.floor(hours / 24) + " days ago";
    }

    openTrip(v) {
        this.action.doAction({ type: "ir.actions.act_window", res_model: "fleetops.shipment", res_id: v.trip_id, views: [[false, "form"]] });
    }

    openSettings() {
        this.action.doAction("fleetops.action_fleetops_proof_settings");
    }
}
registry.category("actions").add("fleetops_live_map", FleetopsLiveMap);
