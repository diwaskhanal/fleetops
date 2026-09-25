from odoo import models, fields, api
from odoo.exceptions import ValidationError

FUEL_PRICE_PER_LITRE = 170.0
HANDLING_RATE_PER_KG = 1.0
DISCOUNT_TIERS = [(30, 0.20), (15, 0.15), (7, 0.10), (3, 0.05)]

# Representative rates per vehicle type, used only for the customer's estimate
# before a manager assigns a real vehicle. Kept separate from actual vehicle
# records so estimates don't leak fleet-specific pricing.
VEHICLE_TYPE_RATES = {
    'bike': {'fuel_efficiency': 35.0, 'daily_rate': 1500.0, 'hourly_rate': 150.0},
    'van': {'fuel_efficiency': 12.0, 'daily_rate': 5000.0, 'hourly_rate': 500.0},
    'truck': {'fuel_efficiency': 8.0, 'daily_rate': 10000.0, 'hourly_rate': 1000.0},
}


class FleetopsShipmentRequest(models.Model):
    _name = 'fleetops.shipment.request'
    _description = 'Shipment Request'
    _inherit = ['mail.thread']

    name = fields.Char(string='Reference', required=True, copy=False, readonly=True, default='New')
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)
    customer_id = fields.Many2one('fleetops.customer', string='Customer', required=True, tracking=True)
    vehicle_type = fields.Selection([
        ('bike', 'Motorcycle'),
        ('van', 'Van'),
        ('truck', 'Truck'),
    ], required=True, default='truck', tracking=True)
    origin_id = fields.Many2one('fleetops.location', string='Origin', required=True)
    destination_id = fields.Many2one('fleetops.location', string='Destination', required=True)
    preferred_vehicle_id = fields.Many2one(
        'fleetops.vehicle', string='Preferred Vehicle',
        domain="[('vehicle_type', '=', vehicle_type), ('status', '=', 'available')]",
        help="Optional. Pick a specific vehicle if you care which one is used. "
             "Only currently available vehicles are shown.")
    min_cargo_capacity = fields.Float(
        string='Min Cargo Capacity for This Type', compute='_compute_min_cargo_capacity',
        help="The smallest max-capacity among our vehicles of this type, so your request is "
             "guaranteed deliverable regardless of which one gets assigned.")
    weight = fields.Float(string='Cargo Weight (kg)')
    distance_km = fields.Float(string='Distance (km)')
    booked_days = fields.Integer(string='Booked Days', default=1)
    extra_hours = fields.Float(string='Extra Hours')
    notes = fields.Text()
    currency_id = fields.Many2one('res.currency', default=lambda self: self.env.ref('base.NPR', raise_if_not_found=False) or self.env.company.currency_id)
    estimated_cost = fields.Monetary(compute='_compute_estimated_cost', store=True, currency_field='currency_id')
    status = fields.Selection([
        ('submitted', 'Submitted'),
        ('approved', 'Approved'),
        ('rejected', 'Rejected'),
    ], default='submitted', tracking=True)
    shipment_id = fields.Many2one('fleetops.shipment', string='Shipment', readonly=True, copy=False)

    @api.depends('vehicle_type')
    def _compute_min_cargo_capacity(self):
        for rec in self:
            vehicles = self.env['fleetops.vehicle'].sudo().search([
                ('company_id', '=', rec.company_id.id),
                ('vehicle_type', '=', rec.vehicle_type),
            ])
            rec.min_cargo_capacity = min(vehicles.mapped('max_weight_capacity')) if vehicles else 0.0

    @api.depends('vehicle_type', 'weight', 'distance_km', 'booked_days', 'extra_hours')
    def _compute_estimated_cost(self):
        for rec in self:
            rates = VEHICLE_TYPE_RATES.get(rec.vehicle_type, VEHICLE_TYPE_RATES['truck'])
            fuel_cost = 0.0
            if rates['fuel_efficiency'] > 0:
                fuel_cost = rec.distance_km / rates['fuel_efficiency'] * FUEL_PRICE_PER_LITRE
            time_charge = rec.booked_days * rates['daily_rate'] + rec.extra_hours * rates['hourly_rate']
            discount_pct = 0.0
            for min_days, pct in DISCOUNT_TIERS:
                if rec.booked_days >= min_days:
                    discount_pct = pct
                    break
            handling = rec.weight * HANDLING_RATE_PER_KG
            rec.estimated_cost = fuel_cost + time_charge * (1 - discount_pct) + handling

    @api.constrains('distance_km', 'booked_days', 'extra_hours', 'weight')
    def _check_non_negative(self):
        for rec in self:
            if rec.distance_km < 0 or rec.booked_days < 0 or rec.extra_hours < 0 or rec.weight < 0:
                raise ValidationError("Distance, booked days, extra hours and weight cannot be negative.")

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', 'New') == 'New':
                vals['name'] = self.env['ir.sequence'].next_by_code('fleetops.shipment.request') or 'New'
        return super().create(vals_list)

    def action_approve(self):
        self.ensure_one()
        if self.status != 'submitted':
            raise ValidationError("Only submitted requests can be approved.")
        return {
            'type': 'ir.actions.act_window',
            'name': 'Assign Vehicle & Driver',
            'res_model': 'fleetops.shipment.request.approve',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_request_id': self.id,
                'default_vehicle_id': self.preferred_vehicle_id.id,
            },
        }

    def action_reject(self):
        self.write({'status': 'rejected'})
