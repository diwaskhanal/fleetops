/** @odoo-module **/
import { Component, onWillStart, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { formatCurrency } from "@web/core/currency";

const VEHICLE_TYPES = { truck: "Truck", van: "Van", bike: "Motorcycle" };
const MAINT_TYPES = { preventive: "Preventive service", repair: "Repair", inspection: "Inspection" };
const VEHICLE_STATUS = { available: ["Available", "success"], in_transit: ["On the road", "warning"], maintenance: ["In maintenance", "danger"] };
const MAINT_STATUS = { planned: ["Planned", "info"], in_progress: ["In progress", "warning"], done: ["Done", "success"], cancelled: ["Cancelled", "danger"] };

function money(amount, currency) {
    return formatCurrency(amount || 0, currency ? currency[0] : false);
}

function day(value) {
    return value ? String(value).substring(0, 10) : "";
}

const REQUEST_STATUS = {
    submitted: ["Pending", "warning"],
    approved: ["Approved", "success"],
    rejected: ["Rejected", "danger"],
    cancelled: ["Cancelled", "secondary"],
};

function requestCard(r, withActions) {
    const st = REQUEST_STATUS[r.status] || [r.status, "secondary"];
    const extra = (r.stop_ids || []).length - 2;
    const route = (r.origin_id ? r.origin_id[1] : "?") + " \u2192 " + (r.destination_id ? r.destination_id[1] : "?");
    return {
        title: r.name, subtitle: r.customer_id ? r.customer_id[1] : "",
        badge: st[0], badgeClass: st[1],
        meta: [
            { icon: "fa-road", text: route + (extra > 0 ? "  (+" + extra + " stop(s))" : "") },
            { icon: "fa-truck", text: VEHICLE_TYPES[r.vehicle_type] || "" },
            { icon: "fa-calendar", text: day(r.scheduled_start) + " to " + day(r.expected_delivery) },
            { icon: "fa-money", text: money(r.estimated_cost, r.currency_id) },
            ...(r.shipment_id ? [{ icon: "fa-link", text: "Shipment " + r.shipment_id[1] }] : []),
        ],
        actions: withActions ? [{ name: "approve", label: "Approve" }, { name: "reject", label: "Reject" }] : [],
    };
}

function invoiceCard(r) {
    const st = { unpaid: ["Unpaid", "danger"], partial: ["Partly paid", "warning"], paid: ["Paid", "success"] }[r.payment_state] || ["Unpaid", "danger"];
    return {
        title: "INV-" + String(r.name || "").replace("SHP-", ""), subtitle: (r.customer_id ? r.customer_id[1] : "No customer") + " \u00b7 " + r.name,
        badge: st[0], badgeClass: st[1],
        meta: [
            { icon: "fa-money", text: "Total " + money(r.final_cost, r.currency_id) },
            { icon: "fa-check", text: "Paid " + money(r.amount_paid, r.currency_id) },
            { icon: "fa-exclamation-circle", text: "Balance " + money(r.balance, r.currency_id) },
            { icon: "fa-calendar", text: "Delivered " + day(r.pod_delivered_at) },
        ],
        actions: [{ name: "printInvoice", label: "Print invoice" }],
    };
}

const HUBS = {
    customers: {
        title: "Customers",
        subtitle: "Your customers, their portal access and invitations in one place.",
        tabs: [
            {
                key: "customers", label: "Customers", model: "fleetops.customer",
                fields: ["name", "phone", "email", "shipment_count", "user_id"], order: "name asc",
                newLabel: "New Customer", empty: "No customers yet.",
                card: (r) => ({
                    title: r.name, subtitle: r.email || "",
                    badge: r.user_id ? "Portal access" : "No login", badgeClass: r.user_id ? "success" : "secondary",
                    meta: [
                        { icon: "fa-truck", text: (r.shipment_count || 0) + " shipment(s)" },
                        ...(r.phone ? [{ icon: "fa-phone", text: r.phone }] : []),
                    ],
                    actions: r.user_id ? [] : [{ name: "sendInvite", label: "Send invitation" }],
                }),
            },
            {
                key: "invites", label: "Invitations", model: "fleetops.customer.invite",
                fields: ["name", "email", "state", "expires_at", "link", "customer_id"], order: "create_date desc",
                newLabel: "New Invitation", empty: "No invitations yet.",
                card: (r) => {
                    const expired = r.state === "pending" && r.expires_at &&
                        new Date(String(r.expires_at).replace(" ", "T") + "Z") < new Date();
                    let badge = "Pending", cls = "warning";
                    if (r.state === "used") { badge = "Used"; cls = "success"; }
                    else if (expired) { badge = "Expired"; cls = "danger"; }
                    return {
                        title: r.name || r.email || "Open invitation", subtitle: r.email || "",
                        badge, badgeClass: cls,
                        meta: [
                            { icon: "fa-clock-o", text: "Expires " + day(r.expires_at) },
                            ...(r.customer_id ? [{ icon: "fa-user", text: r.customer_id[1] }] : []),
                        ],
                        actions: r.state === "pending" && !expired ? [{ name: "copyLink", label: "Copy link" }] : [],
                    };
                },
            },
        ],
    },
    vehicles: {
        title: "Fleet",
        subtitle: "Your vehicles, drivers, maintenance, documents and costs in one place.",
        tabs: [
            {
                key: "vehicles", label: "Vehicles", model: "fleetops.vehicle",
                fields: ["name", "license_plate", "vehicle_type", "status", "driver_id", "max_weight_capacity", "odometer_km", "next_service_date"],
                order: "name asc", newLabel: "New Vehicle", empty: "No vehicles yet.",
                card: (r) => {
                    const st = VEHICLE_STATUS[r.status] || [r.status, "secondary"];
                    return {
                        title: r.name, subtitle: (r.license_plate || "") + " \u00b7 " + (VEHICLE_TYPES[r.vehicle_type] || ""),
                        badge: st[0], badgeClass: st[1],
                        meta: [
                            { icon: "fa-user", text: r.driver_id ? r.driver_id[1] : "No driver assigned" },
                            { icon: "fa-balance-scale", text: "Up to " + (r.max_weight_capacity || 0) + " kg" },
                            { icon: "fa-tachometer", text: Math.round(r.odometer_km || 0).toLocaleString() + " km" },
                            { icon: "fa-wrench", text: r.next_service_date ? "Next service " + day(r.next_service_date) : "No service plan" },
                        ],
                        actions: [],
                    };
                },
            },
            {
                key: "drivers", label: "Drivers", model: "fleetops.driver",
                fields: ["name", "license_number", "phone", "is_available", "can_drive_truck", "can_drive_van", "can_drive_bike", "vehicle_ids"],
                order: "name asc", newLabel: "New Driver", empty: "No drivers yet.",
                card: (r) => {
                    const licences = [r.can_drive_truck && "Truck", r.can_drive_van && "Van", r.can_drive_bike && "Motorcycle"].filter(Boolean);
                    return {
                        title: r.name, subtitle: r.license_number ? "Licence " + r.license_number : "",
                        badge: r.is_available ? "Available" : "Busy", badgeClass: r.is_available ? "success" : "warning",
                        meta: [
                            { icon: "fa-phone", text: r.phone || "No phone" },
                            { icon: "fa-id-card-o", text: licences.length ? "Licensed: " + licences.join(", ") : "No vehicle licences" },
                            { icon: "fa-truck", text: (r.vehicle_ids || []).length + " assigned vehicle(s)" },
                        ],
                        actions: [],
                    };
                },
            },
            {
                key: "maintenance", label: "Maintenance", model: "fleetops.maintenance",
                fields: ["name", "vehicle_id", "maintenance_type", "status", "start_date", "is_auto"],
                order: "start_date desc, id desc", newLabel: "New Maintenance Job", empty: "No maintenance jobs yet.",
                card: (r) => {
                    const st = MAINT_STATUS[r.status] || [r.status, "secondary"];
                    return {
                        title: r.name, subtitle: r.vehicle_id ? r.vehicle_id[1] : "",
                        badge: st[0], badgeClass: st[1],
                        meta: [
                            { icon: "fa-cog", text: MAINT_TYPES[r.maintenance_type] || "" },
                            { icon: "fa-calendar", text: r.start_date ? "Starts " + day(r.start_date) : "No date set" },
                            ...(r.is_auto ? [{ icon: "fa-magic", text: "Auto-scheduled" }] : []),
                        ],
                        actions: [],
                    };
                },
            },
            {
                key: "inspections", label: "Inspections", model: "fleetops.inspection",
                fields: ["vehicle_id", "driver_id", "shipment_id", "result", "decision", "date", "odometer_km", "issue_summary"],
                order: "id desc", noNew: true, empty: "No pre-trip inspections yet.",
                card: (r) => {
                    let badge = "All clear", cls = "success";
                    if (r.result === "issues") { badge = "Minor issues"; cls = "warning"; }
                    if (r.result === "blocked") {
                        if (r.decision === "overridden") { badge = "Overridden"; cls = "info"; }
                        else if (r.decision === "reassigned") { badge = "Reassigned"; cls = "secondary"; }
                        else { badge = "Critical: needs decision"; cls = "danger"; }
                    }
                    return {
                        title: r.vehicle_id ? r.vehicle_id[1] : "Inspection",
                        subtitle: (r.driver_id ? r.driver_id[1] : "") + (r.shipment_id ? " \u00b7 " + r.shipment_id[1] : ""),
                        badge, badgeClass: cls,
                        meta: [
                            { icon: "fa-calendar", text: day(r.date) },
                            { icon: "fa-tachometer", text: Math.round(r.odometer_km || 0).toLocaleString() + " km" },
                            ...(r.issue_summary ? [{ icon: "fa-exclamation-triangle", text: r.issue_summary }] : []),
                        ],
                        actions: [],
                    };
                },
            },
            {
                key: "issues", label: "Delivery issues", model: "fleetops.stop",
                domain: [["state", "=", "failed_wait"]],
                fields: ["display_name", "shipment_id", "fail_reason", "fail_suggestion", "fail_note", "fail_at"],
                order: "fail_at asc", formViewRef: "fleetops.view_fleetops_stop_form", noNew: true,
                empty: "No delivery problems waiting for a decision.",
                card: (r) => {
                    const reasons = { customer_absent: "Customer not there", wrong_address: "Wrong or unclear address",
                        refused: "Customer refused", no_access: "Cannot reach the location", other: "Other" };
                    const sugg = { wait: "wait here", retry_later: "come back later", skip: "skip it", return: "return the cargo" };
                    return {
                        title: r.display_name, subtitle: r.shipment_id ? r.shipment_id[1] : "",
                        badge: "Needs decision", badgeClass: "danger",
                        meta: [
                            { icon: "fa-exclamation-triangle", text: reasons[r.fail_reason] || "" },
                            { icon: "fa-comment", text: "Driver suggests: " + (sugg[r.fail_suggestion] || "") },
                            ...(r.fail_note ? [{ icon: "fa-pencil", text: r.fail_note }] : []),
                            { icon: "fa-clock-o", text: "Reported " + String(r.fail_at || "").substring(0, 16) },
                        ],
                        actions: [],
                    };
                },
            },
            {
                key: "documents", label: "Documents", model: "fleetops.document",
                fields: ["name", "number", "expiry_date", "status", "days_left"], order: "expiry_date asc, id asc",
                newLabel: "New Document", empty: "No documents yet. Add insurance, permits and licences to be reminded in time.",
                card: (r) => {
                    const st = { valid: ["Valid", "success"], soon: ["Runs out soon", "warning"], expired: ["Expired", "danger"] }[r.status];
                    return {
                        title: r.name, subtitle: r.number || "", badge: st[0], badgeClass: st[1],
                        meta: [{ icon: "fa-calendar", text: r.expiry_date ? "Valid until " + day(r.expiry_date) : "No end date" }],
                        actions: [],
                    };
                },
            },
            {
                key: "costs", label: "Costs", model: "fleetops.expense",
                fields: ["name", "driver_id", "shipment_id", "date", "amount", "currency_id", "state"], order: "date desc, id desc",
                newLabel: "New Cost", empty: "No costs yet. Drivers can send fuel and other costs from their phone.",
                card: (r) => {
                    const st = { submitted: ["To check", "warning"], approved: ["Approved", "success"], rejected: ["Rejected", "danger"] }[r.state];
                    return {
                        title: money(r.amount, r.currency_id), subtitle: r.name, badge: st[0], badgeClass: st[1],
                        meta: [
                            { icon: "fa-calendar", text: day(r.date) },
                            ...(r.driver_id ? [{ icon: "fa-user", text: r.driver_id[1] }] : []),
                            ...(r.shipment_id ? [{ icon: "fa-truck", text: r.shipment_id[1] }] : []),
                        ],
                        actions: r.state === "submitted" ? [{ name: "approveCost", label: "Approve" }, { name: "rejectCost", label: "Reject" }] : [],
                    };
                },
            },
            {
                key: "places", label: "Places", model: "fleetops.location",
                fields: ["name", "address", "contact_phone", "has_position", "customer_id", "company_id"], order: "name asc",
                newLabel: "New Place", empty: "No places yet.",
                card: (r) => ({
                    title: r.name, subtitle: r.address || "",
                    badge: r.has_position ? "On the map" : "No position", badgeClass: r.has_position ? "success" : "warning",
                    meta: [
                        { icon: "fa-map-marker", text: r.customer_id ? "Added by " + r.customer_id[1] : r.company_id ? "Your place" : "Shared example" },
                        ...(r.contact_phone ? [{ icon: "fa-phone", text: r.contact_phone }] : []),
                    ],
                    actions: [],
                }),
            },
            {
                key: "checklist", label: "Checklist", model: "fleetops.checklist.item",
                fields: ["name", "critical", "sequence"], order: "sequence asc, id asc",
                newLabel: "New Checklist Item", empty: "No checklist items yet.",
                card: (r) => ({
                    title: r.name, subtitle: "",
                    badge: r.critical ? "Critical" : "Normal", badgeClass: r.critical ? "danger" : "secondary",
                    meta: [{ icon: "fa-sort", text: "Position " + r.sequence }],
                    actions: [],
                }),
            },
            {
                key: "sms", label: "SMS", model: "fleetops.sms",
                fields: ["phone", "body", "state", "error", "tries", "shipment_id"],
                order: "id desc", noNew: true, empty: "No SMS messages yet.",
                card: (r) => ({
                    title: r.phone, subtitle: r.shipment_id ? r.shipment_id[1] : "",
                    badge: ({ queued: "Queued", sent: "Sent", failed: "Failed" })[r.state] || r.state,
                    badgeClass: ({ queued: "warning", sent: "success", failed: "danger" })[r.state] || "secondary",
                    meta: [{ icon: "fa-comment", text: r.body }].concat(r.error ? [{ icon: "fa-exclamation-triangle", text: r.error }] : []),
                    actions: [],
                }),
            },
        ],
    },
    requests: {
        title: "Requests",
        subtitle: "Review customer booking requests and turn them into shipments.",
        tabs: [
            {
                key: "pending", label: "Pending approval", model: "fleetops.shipment.request",
                domain: [["status", "=", "submitted"]],
                fields: ["name", "customer_id", "vehicle_type", "status", "estimated_cost", "currency_id", "origin_id", "destination_id", "scheduled_start", "expected_delivery", "stop_ids", "shipment_id"],
                order: "create_date desc", newLabel: "New Request", empty: "Nothing waiting for approval.",
                card: (r) => requestCard(r, true),
            },
            {
                key: "approved", label: "Approved", model: "fleetops.shipment.request",
                domain: [["status", "=", "approved"]],
                fields: ["name", "customer_id", "vehicle_type", "status", "estimated_cost", "currency_id", "origin_id", "destination_id", "scheduled_start", "expected_delivery", "stop_ids", "shipment_id"],
                order: "create_date desc", newLabel: "New Request", empty: "No approved requests yet.",
                card: (r) => requestCard(r, false),
            },
            {
                key: "closed", label: "Closed", model: "fleetops.shipment.request",
                domain: [["status", "in", ["rejected", "cancelled"]]],
                fields: ["name", "customer_id", "vehicle_type", "status", "estimated_cost", "currency_id", "origin_id", "destination_id", "scheduled_start", "expected_delivery", "stop_ids", "shipment_id"],
                order: "create_date desc", newLabel: "New Request", empty: "No closed requests.",
                card: (r) => requestCard(r, false),
            },
        ],
    },
    invoices: {
        title: "Invoices",
        subtitle: "Invoices for delivered shipments, with payment status.",
        tabs: [
            {
                key: "all", label: "All invoices", model: "fleetops.shipment", domain: [["status", "=", "delivered"]],
                fields: ["name", "customer_id", "final_cost", "currency_id", "amount_paid", "balance", "payment_state", "pod_delivered_at"],
                order: "pod_delivered_at desc", noNew: true, empty: "No delivered shipments yet.", card: (r) => invoiceCard(r),
            },
            {
                key: "unpaid", label: "Unpaid", model: "fleetops.shipment",
                domain: [["status", "=", "delivered"], ["payment_state", "!=", "paid"]],
                fields: ["name", "customer_id", "final_cost", "currency_id", "amount_paid", "balance", "payment_state", "pod_delivered_at"],
                order: "pod_delivered_at asc", noNew: true, empty: "Everything delivered has been paid.", card: (r) => invoiceCard(r),
            },
            {
                key: "paid", label: "Paid", model: "fleetops.shipment",
                domain: [["status", "=", "delivered"], ["payment_state", "=", "paid"]],
                fields: ["name", "customer_id", "final_cost", "currency_id", "amount_paid", "balance", "payment_state", "pod_delivered_at"],
                order: "pod_delivered_at desc", noNew: true, empty: "No paid invoices yet.", card: (r) => invoiceCard(r),
            },
        ],
    },
    team: {
        title: "Team",
        subtitle: "Your staff, their roles, invitations and bulk imports in one place.",
        headerActions: [
            { label: "Invite member", newModel: "fleetops.team.invitation", cls: "btn-primary" },
            { label: "Bulk import", xmlid: "fleetops.action_fleetops_team_bulk_invite", cls: "btn-secondary" },
        ],
        tabs: [
            {
                key: "members", label: "Members", model: "res.users",
                fields: ["name", "login", "fleetops_role", "active"], order: "name asc",
                domain: [["id", "not in", [1, 2]], ["fleetops_role", "!=", "customer"]],
                context: { active_test: false },
                formViewRef: "fleetops.view_fleetops_team_form",
                noNew: true, empty: "No team members yet.",
                card: (r) => {
                    const roles = { owner: ["Owner", "success"], manager: ["Manager", "info"], driver: ["Driver", "secondary"] };
                    const role = roles[r.fleetops_role] || ["No role", "secondary"];
                    return {
                        title: r.name, subtitle: r.login || "",
                        badge: role[0], badgeClass: role[1],
                        meta: r.active
                            ? [{ icon: "fa-check-circle", text: "Active" }]
                            : [{ icon: "fa-ban", text: "Deactivated" }],
                        actions: [],
                    };
                },
            },
            {
                key: "invitations", label: "Invitations", model: "fleetops.team.invitation",
                fields: ["name", "email", "fleetops_role", "state", "expires_at", "link", "user_id"],
                order: "create_date desc", newLabel: "New Invitation", empty: "No invitations yet.",
                card: (r) => {
                    const roleNames = { owner: "Owner", manager: "Manager", driver: "Driver" };
                    const expired = r.state === "pending" && r.expires_at &&
                        new Date(String(r.expires_at).replace(" ", "T") + "Z") < new Date();
                    let badge = "Pending", cls = "warning";
                    if (r.state === "used") { badge = "Accepted"; cls = "success"; }
                    else if (expired) { badge = "Expired"; cls = "danger"; }
                    return {
                        title: r.name || r.email, subtitle: r.email || "",
                        badge, badgeClass: cls,
                        meta: [
                            { icon: "fa-id-badge", text: roleNames[r.fleetops_role] || "" },
                            { icon: "fa-clock-o", text: "Expires " + day(r.expires_at) },
                            ...(r.user_id ? [{ icon: "fa-user", text: r.user_id[1] }] : []),
                        ],
                        actions: r.state === "pending" && !expired ? [{ name: "copyLink", label: "Copy link" }] : [],
                    };
                },
            },
        ],
    },
};

export class FleetopsHub extends Component {
    static template = "fleetops.Hub";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notification = useService("notification");
        const key = ((this.props.action && this.props.action.params) || {}).hub || "customers";
        this.hub = HUBS[key] || HUBS.customers;
        this.state = useState({ tab: this.hub.tabs[0].key, search: "", data: {} });
        onWillStart(async () => await this.loadAll());
    }

    async loadAll() {
        const data = {};
        await Promise.all(this.hub.tabs.map(async (tab) => {
            try {
                data[tab.key] = await this.orm.searchRead(tab.model, tab.domain || [], tab.fields, {
                    order: tab.order, limit: 300, context: tab.context || {},
                });
            } catch (e) {
                console.error("Hub load failed for", tab.model, e);
                data[tab.key] = [];
            }
        }));
        this.state.data = data;
    }

    get currentTab() {
        return this.hub.tabs.find((t) => t.key === this.state.tab) || this.hub.tabs[0];
    }

    tabCount(tab) {
        return (this.state.data[tab.key] || []).length;
    }

    setTab(key) {
        this.state.tab = key;
        this.state.search = "";
    }

    get cards() {
        const tab = this.currentTab;
        const q = (this.state.search || "").trim().toLowerCase();
        return (this.state.data[tab.key] || [])
            .map((r) => ({ id: r.id, raw: r, ...tab.card(r) }))
            .filter((c) => {
                if (!q) {
                    return true;
                }
                const text = [c.title, c.subtitle, c.badge, ...c.meta.map((m) => m.text)].join(" ").toLowerCase();
                return text.includes(q);
            });
    }

    openRecord(card) {
        this.action.doAction({
            type: "ir.actions.act_window", res_model: this.currentTab.model, res_id: card.id,
            views: [[false, "form"]], target: "current",
            context: this.currentTab.formViewRef ? { form_view_ref: this.currentTab.formViewRef } : {},
        });
    }

    newRecord() {
        this.action.doAction({
            type: "ir.actions.act_window", res_model: this.currentTab.model,
            views: [[false, "form"]], target: "current",
        });
    }

    async runHeader(ha) {
        if (ha.newModel) {
            await this.action.doAction({
                type: "ir.actions.act_window", res_model: ha.newModel,
                views: [[false, "form"]], target: "current",
            });
            return;
        }
        await this.action.doAction(ha.xmlid, { onClose: () => this.loadAll() });
    }

    async runAction(card, act) {
        if (act.name === "sendInvite") {
            const result = await this.orm.call("fleetops.customer", "action_send_invitation", [[card.id]]);
            if (!result.views) {
                result.views = [[false, "form"]];
            }
            await this.action.doAction(result);
        } else if (act.name === "approve") {
            const result = await this.orm.call(this.currentTab.model, "action_approve", [[card.id]]);
            if (result && result.type) {
                if (!result.views) {
                    result.views = [[false, "form"]];
                }
                await this.action.doAction(result, { onClose: () => this.loadAll() });
            }
        } else if (act.name === "reject") {
            if (window.confirm("Reject request " + card.title + "?")) {
                await this.orm.call(this.currentTab.model, "action_reject", [[card.id]]);
                await this.loadAll();
            }
        } else if (act.name === "approveCost" || act.name === "rejectCost") {
            await this.orm.call("fleetops.expense", act.name === "approveCost" ? "action_approve" : "action_reject", [[card.id]]);
            await this.loadAll();
        } else if (act.name === "printInvoice") {
            window.open("/report/pdf/fleetops.report_shipment_invoice/" + card.id, "_blank");
        } else if (act.name === "copyLink") {
            try {
                await navigator.clipboard.writeText(card.raw.link);
                this.notification.add("Invitation link copied.", { type: "success" });
            } catch (e) {
                this.notification.add("Could not copy. Open the invitation and copy the link there.", { type: "warning" });
            }
        }
    }
}

registry.category("actions").add("fleetops_hub", FleetopsHub);
