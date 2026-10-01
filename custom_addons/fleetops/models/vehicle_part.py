from dateutil.relativedelta import relativedelta

from odoo import api, fields, models


class FleetopsVehiclePart(models.Model):
    _name = 'fleetops.vehicle.part'
    _description = 'Vehicle Part'
    _order = 'name'

    name = fields.Char(string='Part', required=True)
    vehicle_id = fields.Many2one('fleetops.vehicle', required=True, ondelete='cascade')
    interval_months = fields.Integer(string='Replace every (months)')
    interval_km = fields.Float(string='Replace every (km)')
    last_replaced_date = fields.Date(string='Last replaced')
    last_replaced_km = fields.Float(string='Odometer at last replacement')
    next_due_date = fields.Date(compute='_compute_next_due', store=True)
    next_due_km = fields.Float(compute='_compute_next_due', store=True)

    @api.depends('interval_months', 'interval_km', 'last_replaced_date', 'last_replaced_km')
    def _compute_next_due(self):
        for rec in self:
            if rec.interval_months and rec.last_replaced_date:
                rec.next_due_date = rec.last_replaced_date + relativedelta(months=rec.interval_months)
            else:
                rec.next_due_date = False
            rec.next_due_km = (rec.last_replaced_km or 0.0) + rec.interval_km if rec.interval_km else 0.0

    def _is_due(self, on_date, odometer, km_margin):
        self.ensure_one()
        if self.next_due_date and self.next_due_date <= on_date:
            return True
        if self.next_due_km and self.next_due_km - (km_margin or 0.0) <= (odometer or 0.0):
            return True
        return False
