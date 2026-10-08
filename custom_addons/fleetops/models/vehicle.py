from datetime import timedelta

from dateutil.relativedelta import relativedelta

from odoo import models, fields, api
from odoo.exceptions import ValidationError

class FleetopsVehicle(models.Model):
    _name = 'fleetops.vehicle'
    _description = 'Vehicle'

    name = fields.Char(string='Vehicle Name', required=True)
    license_plate = fields.Char(required=True)
    vehicle_type = fields.Selection([
        ('truck', 'Truck'),
        ('van', 'Van'),
        ('bike', 'Motorcycle'),
    ], required=True, default='truck')
    max_weight_capacity = fields.Float(string='Max Capacity (kg)')
    fuel_efficiency = fields.Float(string='Avg Mileage (km/l)')
    daily_rate = fields.Float(string='Daily Rate (NPR)')
    hourly_rate = fields.Float(string='Hourly Rate (NPR)')
    status = fields.Selection([
        ('available', 'Available'),
        ('in_transit', 'In Transit'),
        ('maintenance', 'Maintenance'),
    ], default='available')
    driver_id = fields.Many2one('fleetops.driver', string='Assigned Driver')
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)
    shipment_ids = fields.One2many('fleetops.shipment', 'vehicle_id', string='Shipments')
    shipment_count = fields.Integer(compute='_compute_shipment_count')
    maintenance_ids = fields.One2many('fleetops.maintenance', 'vehicle_id', string='Maintenance')
    maintenance_count = fields.Integer(compute='_compute_maintenance_count')

    odometer_km = fields.Float(string='Odometer (km)')
    last_lat = fields.Float(string='Last latitude', digits=(10, 6), copy=False)
    last_lng = fields.Float(string='Last longitude', digits=(10, 6), copy=False)
    last_ping_at = fields.Datetime(string='Last position time', copy=False)
    maint_interval_months = fields.Integer(string='Service every (months)')
    maint_interval_days = fields.Integer(string='...plus (days)')
    maint_interval_km = fields.Float(string='Service every (km)')
    maint_km_warning = fields.Float(string='Plan service when within (km)', default=500.0)
    maint_duration_days = fields.Integer(string='Typical downtime (days)', default=1)
    last_service_date = fields.Date(string='Last service date')
    last_service_km = fields.Float(string='Odometer at last service')
    next_service_date = fields.Date(compute='_compute_next_service', store=True)
    next_service_km = fields.Float(compute='_compute_next_service', store=True)
    part_ids = fields.One2many('fleetops.vehicle.part', 'vehicle_id', string='Tracked Parts')

    @api.constrains('max_weight_capacity')
    def _check_capacity(self):
        for rec in self:
            if rec.max_weight_capacity <= 0:
                raise ValidationError("Maximum capacity must be greater than zero.")

    @api.constrains('fuel_efficiency', 'daily_rate', 'hourly_rate')
    def _check_pricing(self):
        for rec in self:
            if rec.fuel_efficiency < 0 or rec.daily_rate < 0 or rec.hourly_rate < 0:
                raise ValidationError("Mileage and rates cannot be negative.")

    def _compute_shipment_count(self):
        for rec in self:
            rec.shipment_count = len(rec.shipment_ids)

    def action_view_shipments(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': 'Shipments',
            'res_model': 'fleetops.shipment',
            'view_mode': 'kanban,list,form',
            'domain': [('vehicle_id', '=', self.id)],
        }

    @api.depends('maintenance_ids')
    def _compute_maintenance_count(self):
        for rec in self:
            rec.maintenance_count = self.env['fleetops.maintenance'].sudo().search_count([('vehicle_id', '=', rec.id)])

    def action_view_maintenance(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': 'Maintenance',
            'res_model': 'fleetops.maintenance',
            'view_mode': 'list,form',
            'domain': [('vehicle_id', '=', self.id)],
            'context': {'default_vehicle_id': self.id},
        }


    @api.depends('last_service_date', 'maint_interval_months', 'maint_interval_days',
                 'last_service_km', 'maint_interval_km')
    def _compute_next_service(self):
        for rec in self:
            if rec.last_service_date and (rec.maint_interval_months or rec.maint_interval_days):
                rec.next_service_date = rec.last_service_date + relativedelta(
                    months=rec.maint_interval_months, days=rec.maint_interval_days)
            else:
                rec.next_service_date = False
            rec.next_service_km = (rec.last_service_km or 0.0) + rec.maint_interval_km if rec.maint_interval_km else 0.0

    @api.model
    def _cron_maintenance_scheduler(self):
        today = fields.Date.context_today(self)
        for vehicle in self.sudo().search([]):
            try:
                with self.env.cr.savepoint():
                    vehicle._auto_schedule_maintenance(today)
            except Exception:
                import logging
                logging.getLogger(__name__).exception('Auto maintenance failed for %s', vehicle.name)
        self.env['fleetops.maintenance'].sudo()._send_due_reminders(today)

    def _auto_schedule_maintenance(self, today):
        self.ensure_one()
        if not (self.next_service_date or self.next_service_km):
            return False
        Maint = self.env['fleetops.maintenance'].sudo()
        if Maint.search_count([('vehicle_id', '=', self.id), ('maintenance_type', '=', 'preventive'),
                               ('status', 'in', ('planned', 'in_progress'))]):
            return False
        cutoff = fields.Datetime.subtract(fields.Datetime.now(), days=7)
        if Maint.search_count([('vehicle_id', '=', self.id), ('is_auto', '=', True),
                               ('status', '=', 'cancelled'), ('write_date', '>=', cutoff)]):
            return False
        candidates, reasons = [], []
        if self.next_service_date and (self.next_service_date - today).days <= 30:
            candidates.append(max(self.next_service_date, today))
            reasons.append('time interval: due %s' % self.next_service_date)
        if self.next_service_km and (self.odometer_km or 0.0) >= self.next_service_km - (self.maint_km_warning or 0.0):
            candidates.append(today + timedelta(days=7))
            reasons.append('mileage: %.0f km now, due at %.0f km' % (self.odometer_km or 0.0, self.next_service_km))
        if not candidates:
            return False
        start = min(candidates)
        end = start + timedelta(days=max(self.maint_duration_days or 1, 1))
        parts = self.part_ids.filtered(lambda p: p._is_due(start, self.odometer_km, self.maint_km_warning))
        lines = ['Automatically scheduled (%s).' % '; '.join(reasons)]
        if parts:
            lines.append('Parts due for replacement: %s.' % ', '.join(parts.mapped('name')))
        return Maint.create({
            'name': 'Scheduled service - %s' % self.name,
            'vehicle_id': self.id,
            'maintenance_type': 'preventive',
            'description': '\n'.join(lines),
            'start_date': start,
            'end_date': end,
            'is_auto': True,
            'part_ids': [(6, 0, parts.ids)],
        })

    def _record_ping(self, lat, lng, source='phone'):
        self.ensure_one()
        veh = self.sudo()
        now = fields.Datetime.now()
        previous = veh.last_ping_at
        veh.write({'last_lat': lat, 'last_lng': lng, 'last_ping_at': now})
        if previous and (now - previous).total_seconds() < 20:
            return
        trip = self.env['fleetops.shipment'].sudo().search(
            [('vehicle_id', '=', veh.id), ('status', '=', 'in_transit')], limit=1)
        self.env['fleetops.vehicle.position'].sudo().create({
            'vehicle_id': veh.id, 'shipment_id': trip.id or False, 'lat': lat, 'lng': lng,
            'recorded_at': now, 'source': source})
