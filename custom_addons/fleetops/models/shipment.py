from odoo import models, fields, api
from odoo.exceptions import ValidationError, UserError

FUEL_PRICE_PER_LITRE = 170.0   # NPR
HANDLING_RATE_PER_KG = 1.0     # NPR
# (minimum booked days, discount on the time charge), highest tier first
DISCOUNT_TIERS = [(30, 0.20), (15, 0.15), (7, 0.10), (3, 0.05)]

CANCEL_REASONS = [
    ('customer_cancelled', 'Customer cancelled the booking'),
    ('duplicate', 'Duplicate shipment'),
    ('no_vehicle_driver', 'No vehicle or driver available'),
    ('vehicle_issue', 'Vehicle problem'),
    ('entered_by_mistake', 'Entered by mistake / wrong details'),
    ('other', 'Other (details required)'),
]
# Only these reasons allow the owner to reopen a cancelled shipment
REOPENABLE_REASONS = {'no_vehicle_driver', 'vehicle_issue', 'entered_by_mistake'}
ALLOWED_TRANSITIONS = {
    'draft': {'confirmed', 'cancelled'},
    'confirmed': {'in_transit', 'cancelled'},
    'in_transit': {'delivered'},
    'delivered': set(),
    'cancelled': {'draft'},
}
IN_TRANSIT_LOCKED = {'vehicle_id', 'driver_id', 'customer_id', 'origin_id', 'destination_id',
                     'weight', 'distance_km', 'booked_days', 'extra_hours', 'scheduled_start', 'stop_ids'}
POD_FIELDS = {'pod_photo', 'pod_photo_filename', 'pod_received_by'}
CANCEL_FIELDS = {'cancel_reason', 'cancel_note', 'cancelled_by', 'cancelled_at'}
TECHNICAL_FIELDS = {'message_main_attachment_id', 'message_follower_ids', 'activity_ids', 'message_ids'}


class FleetopsShipment(models.Model):
    _name = 'fleetops.shipment'
    _description = 'Shipment'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'fleetops.stop.mixin']

    name = fields.Char(string='Reference', required=True, copy=False, readonly=True, default='New', tracking=True)
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)
    vehicle_id = fields.Many2one(
        'fleetops.vehicle', string='Vehicle', required=True, tracking=True,
        domain="[('status', '=', 'available')]")
    driver_id = fields.Many2one(
        'fleetops.driver', string='Driver', required=True, tracking=True,
        domain="[('is_available', '=', True)]")
    customer_id = fields.Many2one('fleetops.customer', string='Customer', tracking=True)
    origin_id = fields.Many2one('fleetops.location', string='Origin')
    destination_id = fields.Many2one('fleetops.location', string='Destination')
    weight = fields.Float(string='Cargo Weight (kg)', tracking=True)
    stop_ids = fields.One2many('fleetops.stop', 'shipment_id', string='Stops')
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

    cancel_reason = fields.Selection(CANCEL_REASONS, string='Cancellation Reason', tracking=True, copy=False)
    cancel_note = fields.Text(string='Cancellation Details', copy=False)
    cancelled_by = fields.Many2one('res.users', string='Cancelled By', copy=False)
    cancelled_at = fields.Datetime(string='Cancelled At', copy=False)
    can_reopen = fields.Boolean(compute='_compute_can_reopen')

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

    @api.constrains('stop_ids')
    def _check_stops(self):
        self._validate_stops()

    @api.constrains('origin_id', 'destination_id', 'stop_ids')
    def _check_route_present(self):
        for rec in self:
            if not rec.stop_ids and not (rec.origin_id and rec.destination_id):
                raise ValidationError("Choose an origin and a destination, or add stops.")

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', 'New') == 'New':
                vals['name'] = self.env['ir.sequence'].next_by_code('fleetops.shipment') or 'New'
        return super().create(vals_list)

    @api.depends('status', 'cancel_reason')
    def _compute_can_reopen(self):
        is_owner = self.env.user.has_group('fleetops.group_fleetops_owner')
        for rec in self:
            rec.can_reopen = bool(is_owner and rec.status == 'cancelled'
                                  and rec.cancel_reason in REOPENABLE_REASONS)

    def _check_lock_rules(self, vals):
        is_owner = self.env.user.has_group('fleetops.group_fleetops_owner')
        changed = set(vals) - TECHNICAL_FIELDS
        new_status = vals.get('status')
        for rec in self:
            keys = set(changed)
            if new_status == rec.status:
                keys.discard('status')
            if rec.status == 'delivered':
                bad = [k for k in keys if not (k in POD_FIELDS and not rec[k])]
                if bad:
                    raise UserError(
                        "%s is delivered and locked. It cannot be edited or moved. "
                        "Use 'Log note' in the chatter to add remarks." % rec.name)
                continue
            if rec.status == 'cancelled':
                if new_status == 'draft':
                    if not is_owner:
                        raise UserError("Only the company owner can reopen a cancelled shipment.")
                    if rec.cancel_reason not in REOPENABLE_REASONS:
                        raise UserError("%s was cancelled for a reason that does not allow reopening. "
                                        "Create a new shipment instead." % rec.name)
                    if keys - {'status'} - CANCEL_FIELDS:
                        raise UserError("Reopening cannot change other fields.")
                elif keys:
                    raise UserError("%s is cancelled and locked." % rec.name)
                continue
            if new_status and new_status != rec.status:
                if new_status not in ALLOWED_TRANSITIONS.get(rec.status, set()):
                    raise UserError("A shipment cannot move from '%s' to '%s'." % (rec.status, new_status))
                if new_status == 'cancelled' and not self.env.context.get('cancel_via_wizard'):
                    raise UserError("Use the Cancel button so a reason can be recorded.")
            if rec.status == 'in_transit':
                bad = keys & IN_TRANSIT_LOCKED
                if bad:
                    raise UserError("%s is in transit. Vehicle, driver, route, weight and pricing can no "
                                    "longer be changed." % rec.name)

    def write(self, vals):
        if not self.env.su:
            self._check_lock_rules(vals)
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

        vals = dict(vals)
        if vals.get('status') == 'delivered' and 'pod_delivered_at' not in vals:
            vals['pod_delivered_at'] = fields.Datetime.now()
        if vals.get('status') == 'draft':
            for rec in self:
                if rec.status == 'cancelled':
                    label = dict(CANCEL_REASONS).get(rec.cancel_reason, 'unknown')
                    rec.message_post(body="Shipment reopened (it was cancelled: %s)." % label)
            vals.update({'cancel_reason': False, 'cancel_note': False,
                         'cancelled_by': False, 'cancelled_at': False})
        res = super().write(vals)
        if 'status' in vals:
            for rec in self:
                if not rec.vehicle_id:
                    continue
                vehicle = rec.vehicle_id.sudo()
                if vals.get('status') == 'delivered' and rec.distance_km:
                    vehicle.odometer_km += rec.distance_km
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

    def unlink(self):
        if not self.env.su:
            is_owner = self.env.user.has_group('fleetops.group_fleetops_owner')
            for rec in self:
                if rec.status == 'draft':
                    continue
                if rec.status == 'cancelled' and is_owner:
                    continue
                raise UserError("%s cannot be deleted. Managers can delete Draft shipments; only the "
                                "owner can delete Cancelled ones." % rec.name)
        return super().unlink()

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
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': 'Cancel Shipment',
            'res_model': 'fleetops.shipment.cancel',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_shipment_id': self.id},
        }

    def action_reopen(self):
        self.write({'status': 'draft'})
        for rec in self:
            rec.message_post(body="Shipment is back in Draft.")
