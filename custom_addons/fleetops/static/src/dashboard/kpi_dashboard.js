/** @odoo-module **/
import { Component, onWillStart, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { user } from "@web/core/user";

const STATUS_LABELS = {
    draft: "Draft",
    confirmed: "Confirmed",
    in_transit: "In Transit",
    delivered: "Delivered",
    cancelled: "Cancelled",
};
const STATUS_COLORS = {
    draft: "#94a3b8",
    confirmed: "#3b82f6",
    in_transit: "#f59e0b",
    delivered: "#22c55e",
    cancelled: "#ef4444",
};

export class FleetopsKpiDashboard extends Component {
    static template = "fleetops.KpiDashboard";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.state = useState({
            tab: "overview",
            total: 0,
            in_transit: 0,
            delivered_this_month: 0,
            revenue_this_month: 0,
            isManager: false,
            upcoming: [],
            todos: [],
            attention: [],
            statusRows: [],
            monthRows: [],
            vehicleRows: [],
        });
        onWillStart(async () => await this.loadData());
    }

    setTab(tab) {
        this.state.tab = tab;
    }

    daysFrom(dateStr) {
        if (!dateStr) {
            return null;
        }
        const today = new Date();
        today.setHours(0, 0, 0, 0);
        const d = new Date(dateStr.substring(0, 10) + "T00:00:00");
        return Math.round((d - today) / 86400000);
    }

    dayLabel(days) {
        if (days === null) {
            return "No date";
        }
        if (days < 0) {
            return Math.abs(days) + " day(s) overdue";
        }
        if (days === 0) {
            return "Today";
        }
        if (days === 1) {
            return "Tomorrow";
        }
        return "in " + days + " days";
    }

    dayClass(days) {
        if (days === null) {
            return "text-muted";
        }
        if (days < 0) {
            return "text-danger fw-bold";
        }
        if (days <= 2) {
            return "text-warning fw-bold";
        }
        return "text-muted";
    }

    async loadTodos() {
        const rows = await this.orm.searchRead(
            "mail.activity",
            [["user_id", "=", user.userId], ["res_model", "in", ["fleetops.maintenance", "fleetops.shipment", "fleetops.inspection"]]],
            ["summary", "date_deadline", "res_id", "res_model"],
            { order: "date_deadline asc, id desc", limit: 10 }
        );
        this.state.todos = rows.map((r) => {
            const days = this.daysFrom(r.date_deadline);
            return { id: r.id, res_id: r.res_id, res_model: r.res_model, summary: r.summary || "Maintenance reminder",
                     label: this.dayLabel(days), cls: this.dayClass(days) };
        });
    }

    async loadAnalytics() {
        const rows = await this.orm.searchRead(
            "fleetops.shipment",
            [],
            ["status", "final_cost", "vehicle_id", "pod_delivered_at", "write_date"],
            { limit: 1000 }
        );
        const counts = {};
        for (const r of rows) {
            counts[r.status] = (counts[r.status] || 0) + 1;
        }
        const maxCount = Math.max(1, ...Object.values(counts));
        this.state.statusRows = Object.keys(STATUS_LABELS).map((k) => ({
            key: k, label: STATUS_LABELS[k], value: counts[k] || 0, color: STATUS_COLORS[k],
            pct: Math.round(((counts[k] || 0) / maxCount) * 100),
        }));

        const now = new Date();
        const months = [];
        for (let i = 5; i >= 0; i--) {
            const d = new Date(now.getFullYear(), now.getMonth() - i, 1);
            months.push({
                key: d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0"),
                label: d.toLocaleString("en-US", { month: "short" }),
                value: 0,
            });
        }
        for (const r of rows) {
            if (r.status !== "delivered") {
                continue;
            }
            const stamp = (r.pod_delivered_at || r.write_date || "").substring(0, 7);
            const m = months.find((x) => x.key === stamp);
            if (m) {
                m.value += r.final_cost || 0;
            }
        }
        const maxRev = Math.max(1, ...months.map((m) => m.value));
        this.state.monthRows = months.map((m) => ({
            ...m, pct: Math.round((m.value / maxRev) * 100), text: Math.round(m.value).toLocaleString(),
        }));

        const perVehicle = {};
        for (const r of rows) {
            if (r.vehicle_id) {
                const name = r.vehicle_id[1];
                perVehicle[name] = (perVehicle[name] || 0) + 1;
            }
        }
        const top = Object.entries(perVehicle).sort((a, b) => b[1] - a[1]).slice(0, 5);
        const maxVeh = Math.max(1, ...top.map((t) => t[1]));
        this.state.vehicleRows = top.map((t) => ({
            label: t[0], value: t[1], pct: Math.round((t[1] / maxVeh) * 100),
        }));
    }

    async loadData() {
        const total = await this.orm.searchCount("fleetops.shipment", []);
        const in_transit = await this.orm.searchCount("fleetops.shipment", [["status", "=", "in_transit"]]);

        const now = new Date();
        const monthStart = new Date(now.getFullYear(), now.getMonth(), 1).toISOString().split("T")[0];

        const delivered_this_month = await this.orm.searchCount("fleetops.shipment", [
            ["status", "=", "delivered"],
            ["write_date", ">=", monthStart],
        ]);

        const deliveredRecords = await this.orm.searchRead(
            "fleetops.shipment",
            [["status", "=", "delivered"], ["write_date", ">=", monthStart]],
            ["final_cost"]
        );
        const revenue_this_month = deliveredRecords.reduce((sum, r) => sum + (r.final_cost || 0), 0);
        const isManager = await user.hasGroup("fleetops.group_fleetops_manager");

        let upcoming = [];
        try {
            const jobs = await this.orm.searchRead(
                "fleetops.maintenance",
                [["status", "in", ["planned", "in_progress"]]],
                ["name", "vehicle_id", "start_date", "status"],
                { order: "start_date asc, id asc", limit: 8 }
            );
            upcoming = jobs.map((j) => {
                const days = this.daysFrom(j.start_date);
                return { id: j.id, name: j.name, vehicle: j.vehicle_id ? j.vehicle_id[1] : "",
                         status: j.status, label: this.dayLabel(days), cls: this.dayClass(days) };
            });
        } catch (e) {
            upcoming = [];
        }

        Object.assign(this.state, { total, in_transit, delivered_this_month, revenue_this_month, isManager, upcoming });
        try {
            await this.loadTodos();
        } catch (e) {
            this.state.todos = [];
        }
        if (isManager) {
            try {
                await this.loadAttention();
            } catch (e) {
                console.error("Attention failed", e);
            }
            try {
                await this.loadAnalytics();
            } catch (e) {
                console.error("Analytics failed", e);
            }
        }
    }

    async loadAttention() {
        const reasons = { customer_absent: "Customer not there", wrong_address: "Wrong or unclear address",
            refused: "Customer refused", no_access: "Cannot reach the location", other: "Other" };
        const items = [];
        const stops = await this.orm.searchRead(
            "fleetops.stop", [["state", "=", "failed_wait"]],
            ["display_name", "shipment_id", "fail_reason", "fail_at"], { order: "fail_at asc", limit: 10 });
        for (const s of stops) {
            items.push({ key: "s" + s.id, model: "fleetops.stop", id: s.id, ref: "fleetops.view_fleetops_stop_form",
                title: "Delivery problem: " + s.display_name, detail: reasons[s.fail_reason] || "Needs a decision",
                when: String(s.fail_at || "").substring(0, 16) });
        }
        const insp = await this.orm.searchRead(
            "fleetops.inspection", [["result", "=", "blocked"], ["decision", "=", "pending"]],
            ["vehicle_id", "issue_summary", "date"], { order: "id asc", limit: 10 });
        for (const i of insp) {
            items.push({ key: "i" + i.id, model: "fleetops.inspection", id: i.id, ref: "",
                title: "Trip blocked: " + (i.vehicle_id ? i.vehicle_id[1] : ""),
                detail: i.issue_summary || "Critical pre-trip problem", when: String(i.date || "").substring(0, 16) });
        }
        this.state.attention = items;
    }

    openRecord(model, id, viewRef) {
        this.action.doAction({
            type: "ir.actions.act_window", res_model: model, res_id: id,
            views: [[false, "form"]], target: "current",
            context: viewRef ? { form_view_ref: viewRef } : {},
        });
    }

    openAttention(item) {
        this.openRecord(item.model, item.id, item.ref);
    }

    openTodo(todo) {
        this.openRecord(todo.res_model, todo.res_id, "");
    }

    openJob(id) {
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "fleetops.maintenance",
            res_id: id,
            views: [[false, "form"]],
            target: "current",
        });
    }

    async markDone(todo) {
        await this.orm.call("mail.activity", "action_feedback", [[todo.id]], {});
        await this.loadTodos();
    }

    openShipments() {
        this.action.doAction("fleetops.action_fleetops_shipment");
    }

    openMaintenance() {
        this.action.doAction("fleetops.action_fleetops_maintenance");
    }

    openPivot() {
        this.action.doAction("fleetops.action_fleetops_dashboard");
    }
}

registry.category("actions").add("fleetops_kpi_dashboard", FleetopsKpiDashboard);
