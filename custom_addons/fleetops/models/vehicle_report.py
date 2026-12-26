from odoo import fields, models, tools


class FleetopsVehicleReport(models.Model):
    """One line per vehicle and month: what it earned and what it cost."""
    _name = 'fleetops.vehicle.report'
    _description = 'Vehicle Income and Costs'
    _auto = False
    _order = 'month desc, vehicle_id'
    _rec_name = 'vehicle_id'

    month = fields.Date(readonly=True)
    vehicle_id = fields.Many2one('fleetops.vehicle', readonly=True)
    company_id = fields.Many2one('res.company', readonly=True)
    trips = fields.Integer(readonly=True)
    distance_km = fields.Float(string='Km driven', readonly=True)
    income = fields.Float(string='Income (before tax)', readonly=True)
    trip_costs = fields.Float(string='Fuel and trip costs', readonly=True)
    maintenance_costs = fields.Float(string='Maintenance', readonly=True)
    profit = fields.Float(string='Left over', readonly=True)

    def init(self):
        tools.drop_view_if_exists(self.env.cr, self._table)
        self.env.cr.execute("""
            CREATE VIEW fleetops_vehicle_report AS
            SELECT row_number() OVER (ORDER BY month, vehicle_id) AS id, month, vehicle_id, company_id,
                   SUM(trips)::int AS trips, SUM(km) AS distance_km, SUM(income) AS income, SUM(costs) AS trip_costs,
                   SUM(maint) AS maintenance_costs, SUM(income) - SUM(costs) - SUM(maint) AS profit
              FROM (
                SELECT date_trunc('month', pod_delivered_at)::date AS month, vehicle_id, company_id, 1 AS trips,
                       COALESCE(distance_km, 0) AS km, COALESCE(final_cost - COALESCE(tax_amount, 0), 0) AS income,
                       0 AS costs, 0 AS maint
                  FROM fleetops_shipment WHERE status = 'delivered' AND pod_delivered_at IS NOT NULL
                UNION ALL
                SELECT date_trunc('month', date)::date, vehicle_id, company_id, 0, 0, 0, amount, 0
                  FROM fleetops_expense WHERE state = 'approved'
                UNION ALL
                SELECT date_trunc('month', COALESCE(end_date, start_date))::date, vehicle_id, company_id, 0, 0, 0, 0, COALESCE(cost, 0)
                  FROM fleetops_maintenance WHERE status = 'done' AND COALESCE(end_date, start_date) IS NOT NULL
              ) AS lines
             GROUP BY month, vehicle_id, company_id""")
