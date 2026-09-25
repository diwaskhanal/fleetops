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
