/** @odoo-module **/
import { Component, onWillStart, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

export class FleetopsKpiDashboard extends Component {
    static template = "fleetops.KpiDashboard";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.state = useState({
            total: 0,
            in_transit: 0,
            delivered_this_month: 0,
            revenue_this_month: 0,
        });
        onWillStart(async () => await this.loadData());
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
            ["estimated_cost"]
        );
        const revenue_this_month = deliveredRecords.reduce((sum, r) => sum + (r.estimated_cost || 0), 0);

        Object.assign(this.state, { total, in_transit, delivered_this_month, revenue_this_month });
    }
}

registry.category("actions").add("fleetops_kpi_dashboard", FleetopsKpiDashboard);
