from odoo import models, fields, api
from odoo.exceptions import ValidationError, UserError

FUEL_PRICE_PER_LITRE = 170.0   # NPR
HANDLING_RATE_PER_KG = 1.0     # NPR
# (minimum booked days, discount on the time charge), highest tier first
DISCOUNT_TIERS = [(30, 0.20), (15, 0.15), (7, 0.10), (3, 0.05)]


class FleetopsShipment(models.Model):
    _name = 'fleetops.shipment'
    _description = 'Shipment'
    _inherit = ['mail.thread', 'mail.activity.mixin']

    name = fields.Char(string='Reference', required=True, copy=False, readonly=True, default='New', tracking=True)
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)
    vehicle_id = fields.Many2one(
        'fleetops.vehicle', string='Vehicle', required=True, tracking=True,
        domain="[('status', '=', 'available')]")
    driver_id = fields.Many2one(
        'fleetops.driver', string='Driver', required=True, tracking=True,
        domain="[('is_available', '=', True)]")
    customer_id = fields.Many2one('fleetops.customer', string='Customer', tracking=True)
    origin_id = fields.Many2one('fleetops.location', string='Origin', required=True)
    destination_id = fields.Many2one('fleetops.location', string='Destination', required=True)
    weight = fields.Float(string='Cargo Weight (kg)', tracking=True)
    currency_id = fields.Many2one('res.currency', default=lambda self: self.env.ref('base.NPR', raise_if_not_found=False) or self.env.company.currency_id)
    distance_km = fields.Float(string='Distance (km)', tracking=True)
    booked_days = fields.Integer(string='Booked Days', default=1, tracking=True)
    extra_hours = fields.Float(string='Extra Hours', tracking=True)
    scheduled_start = fields.Datetime(string='Scheduled Start', default=fields.Datetime.now, tracking=True)
    expected_delivery = fields.Datetime(string='Expected Delivery', tracking=True)
    estimated_cost = fields.Monetary(compute='_compute_estimated_cost', store=True, currency_field='currency_id')
    pod_photo = fields.Binary(string='Proof of Delivery Photo', attachment=True)
    pod_photo_filename = fields.Char()
    pod_received_by = fields.Char(string='Received By')
    pod_delivered_at = fields.Datetime(string='Delivered At', readonly=True)

    is_manager = fields.Boolean(compute='_compute_is_manager')

    status = fields.Selection([
        ('draft', 'Draft'),
        ('confirmed', 'Confirmed'),
        ('in_transit', 'In Transit'),
        ('delivered', 'Delivered'),
        ('cancelled', 'Cancelled'),
    ], default='draft', tracking=True, group_expand='_group_expand_status')

    def _compute_is_manager(self):
        is_mgr = self.env.user.has_group('fleetops.group_fleetops_manager')
        for rec in self:
            rec.is_manager = is_mgr

    @api.onchange('vehicle_id')
    def _onchange_vehicle_id(self):
        if self.vehicle_id and self.vehicle_id.driver_id:
            self.driver_id = self.vehicle_id.driver_id

    @api.model
    def _group_expand_status(self, values, domain):
        return [key for key, val in self._fields['status'].selection]

    @api.depends('weight', 'distance_km', 'booked_days', 'extra_hours', 'vehicle_id')
    def _compute_estimated_cost(self):
        for rec in self:
            vehicle = rec.vehicle_id
            fuel_cost = 0.0
            if vehicle.fuel_efficiency > 0:
                fuel_cost = rec.distance_km / vehicle.fuel_efficiency * FUEL_PRICE_PER_LITRE
            time_charge = rec.booked_days * vehicle.daily_rate + rec.extra_hours * vehicle.hourly_rate
            discount_pct = 0.0
            for min_days, pct in DISCOUNT_TIERS:
                if rec.booked_days >= min_days:
                    discount_pct = pct
                    break
            handling = rec.weight * HANDLING_RATE_PER_KG
            rec.estimated_cost = fuel_cost + time_charge * (1 - discount_pct) + handling

    @api.constrains('scheduled_start', 'expected_delivery')
    def _check_schedule(self):
        for rec in self:
            if rec.scheduled_start and rec.expected_delivery and rec.expected_delivery < rec.scheduled_start:
                raise ValidationError("Expected delivery cannot be before the scheduled start.")

    @api.constrains('distance_km', 'booked_days', 'extra_hours')
    def _check_pricing_inputs(self):
        for rec in self:
            if rec.distance_km < 0 or rec.booked_days < 0 or rec.extra_hours < 0:
                raise ValidationError("Distance, booked days and extra hours cannot be negative.")

    @api.constrains('weight', 'vehicle_id')
    def _check_weight(self):
        for rec in self:
            if rec.weight <= 0:
                raise ValidationError("Cargo weight must be greater than zero.")
            if rec.vehicle_id and rec.vehicle_id.max_weight_capacity and rec.weight > rec.vehicle_id.max_weight_capacity:
                raise ValidationError(f"Cargo weight exceeds {rec.vehicle_id.name}'s max capacity.")

    @api.constrains('vehicle_id', 'status')
    def _check_vehicle_not_in_maintenance(self):
        for rec in self:
            if rec.status in ('draft', 'confirmed', 'in_transit') and rec.vehicle_id.status == 'maintenance':
                raise ValidationError(f"{rec.vehicle_id.name} is in maintenance and can't be used for a shipment.")

    @api.constrains('driver_id', 'status')
    def _check_driver_availability(self):
        for rec in self:
            if rec.status in ('confirmed', 'in_transit'):
                clashing = self.search([
                    ('driver_id', '=', rec.driver_id.id),
                    ('status', 'in', ('confirmed', 'in_transit')),
                    ('id', '!=', rec.id),
                ])
                if clashing:
                    raise ValidationError(f"{rec.driver_id.name} is already assigned to {clashing[0].name}.")

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', 'New') == 'New':
                vals['name'] = self.env['ir.sequence'].next_by_code('fleetops.shipment') or 'New'
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.su and not self.env.user.has_group('fleetops.group_fleetops_manager'):
            allowed_fields = {'status', 'pod_photo', 'pod_photo_filename', 'pod_received_by'}
            disallowed = set(vals.keys()) - allowed_fields
            if disallowed:
                raise UserError("Drivers can only update delivery status and proof of delivery.")
            if 'status' in vals:
                allowed_transitions = {
                    'confirmed': 'in_transit',
                    'in_transit': 'delivered',
                }
                for rec in self:
                    if allowed_transitions.get(rec.status) != vals['status']:
                        raise UserError("Drivers may only start transit or mark delivery for their own shipments.")

        if vals.get('status') == 'delivered' and 'pod_delivered_at' not in vals:
            vals['pod_delivered_at'] = fields.Datetime.now()
        res = super().write(vals)
        if 'status' in vals:
            for rec in self:
                if not rec.vehicle_id:
                    continue
                vehicle = rec.vehicle_id.sudo()
                if rec.status == 'in_transit':
                    vehicle.status = 'in_transit'
                elif rec.status in ('delivered', 'cancelled') and vehicle.status == 'in_transit':
                    vehicle.status = 'available'
            if vals.get('status') == 'cancelled':
                for rec in self:
                    request = self.env['fleetops.shipment.request'].sudo().search(
                        [('shipment_id', '=', rec.id)], limit=1)
                    if request and request.status != 'cancelled':
                        request.write({'status': 'cancelled'})
        return res

    def action_confirm(self):
        self.write({'status': 'confirmed'})
        for rec in self:
            rec.message_post(body="Shipment confirmed.")

    def action_in_transit(self):
        self.write({'status': 'in_transit'})
        for rec in self:
            rec.message_post(body="Shipment is now in transit.")

    def action_delivered(self):
        self.write({'status': 'delivered'})
        for rec in self:
            rec.message_post(body="Shipment delivered.")

    def action_cancel(self):
        self.write({'status': 'cancelled'})
        for rec in self:
            rec.message_post(body="Shipment cancelled.")
