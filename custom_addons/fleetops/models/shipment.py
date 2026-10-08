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
DELIVERED_EDITABLE = {'overrun_waived', 'overrun_waive_reason', 'payment_ids'}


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
    started_at = fields.Datetime(string='Trip Started', readonly=True, copy=False)
    currency_id = fields.Many2one('res.currency', default=lambda self: self.env.ref('base.NPR', raise_if_not_found=False) or self.env.company.currency_id)
    distance_km = fields.Float(string='Distance (km)', tracking=True)
    booked_days = fields.Integer(string='Booked Days', compute='_compute_duration', store=True)
    extra_hours = fields.Float(string='Extra Hours', compute='_compute_duration', store=True)
    duration_label = fields.Char(string='Duration', compute='_compute_duration_label')
    overrun_hours = fields.Float(string='Hours past schedule', readonly=True, copy=False)
    overrun_waived = fields.Boolean(string='Waive late charge', copy=False, tracking=True)
    overrun_waive_reason = fields.Char(string='Reason for waiving', copy=False)
    overrun_charge = fields.Monetary(string='Late Charge', compute='_compute_overrun_charge', store=True,
                                     currency_field='currency_id')
    final_cost = fields.Monetary(string='Final Cost', compute='_compute_final_cost', store=True,
                                 currency_field='currency_id')
    cost_breakdown = fields.Char(compute='_compute_cost_breakdown')
    live_seen = fields.Char(compute='_compute_live')
    live_map_url = fields.Char(compute='_compute_live')
    live_embed_url = fields.Char(compute='_compute_live')
    available_vehicle_ids = fields.Many2many('fleetops.vehicle', compute='_compute_available', string='Free vehicles')
    available_driver_ids = fields.Many2many('fleetops.driver', compute='_compute_available', string='Free drivers')
    availability_notice = fields.Char(compute='_compute_available')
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

    @api.depends('scheduled_start', 'expected_delivery')
    def _compute_duration(self):
        for rec in self:
            if rec.scheduled_start and rec.expected_delivery and rec.expected_delivery > rec.scheduled_start:
                total_hours = (rec.expected_delivery - rec.scheduled_start).total_seconds() / 3600.0
                days = int(total_hours // 24)
                rec.booked_days = days
                rec.extra_hours = round(total_hours - days * 24, 2)
            else:
                rec.booked_days = 0
                rec.extra_hours = 0.0

    @api.depends('booked_days', 'extra_hours')
    def _compute_duration_label(self):
        for rec in self:
            parts = []
            if rec.booked_days:
                parts.append('%d day(s)' % rec.booked_days)
            if rec.extra_hours:
                parts.append('%.1f h' % rec.extra_hours)
            rec.duration_label = ' '.join(parts) or 'Set the schedule'

    def _cost_parts(self):
        self.ensure_one()
        vehicle = self.vehicle_id
        fuel = 0.0
        if vehicle.fuel_efficiency > 0:
            fuel = self.distance_km / vehicle.fuel_efficiency * FUEL_PRICE_PER_LITRE
        time_charge = self.booked_days * vehicle.daily_rate + self.extra_hours * vehicle.hourly_rate
        discount = 0.0
        for min_days, pct in DISCOUNT_TIERS:
            if self.booked_days >= min_days:
                discount = pct
                break
        handling = self.weight * HANDLING_RATE_PER_KG
        return {'fuel': fuel, 'time': time_charge, 'discount': discount, 'handling': handling,
                'total': fuel + time_charge * (1 - discount) + handling}

    @api.depends('weight', 'distance_km', 'booked_days', 'extra_hours', 'vehicle_id')
    def _compute_estimated_cost(self):
        for rec in self:
            rec.estimated_cost = rec._cost_parts()['total']

    @api.depends('weight', 'distance_km', 'booked_days', 'extra_hours', 'vehicle_id')
    def _compute_cost_breakdown(self):
        for rec in self:
            if not rec.vehicle_id:
                rec.cost_breakdown = 'Pick a vehicle to see the price.'
                continue
            p = rec._cost_parts()
            text = 'Fuel %s + Rental %s' % ('{:,.0f}'.format(p['fuel']), '{:,.0f}'.format(p['time']))
            if p['discount']:
                text += ' - %d%% long-booking discount' % round(p['discount'] * 100)
            text += ' + Handling %s' % '{:,.0f}'.format(p['handling'])
            rec.cost_breakdown = text

    @api.depends('overrun_hours', 'overrun_waived', 'estimated_cost', 'vehicle_id.hourly_rate', 'company_id')
    def _compute_overrun_charge(self):
        Config = self.env['fleetops.proof.config']
        for rec in self:
            if rec.overrun_waived or rec.overrun_hours <= 0:
                rec.overrun_charge = 0.0
                continue
            cfg = Config._for_company(rec.company_id)
            raw = rec.overrun_hours * (rec.vehicle_id.hourly_rate or 0.0)
            cap = rec.estimated_cost * (cfg.overrun_cap_pct or 0.0) / 100.0
            rec.overrun_charge = min(raw, cap)

    @api.depends('estimated_cost', 'overrun_charge')
    def _compute_final_cost(self):
        for rec in self:
            rec.final_cost = rec.estimated_cost + rec.overrun_charge

    def _set_overrun(self):
        Config = self.env['fleetops.proof.config']
        for rec in self.sudo():
            if not rec.expected_delivery or not rec.pod_delivered_at:
                continue
            cfg = Config._for_company(rec.company_id)
            late = (rec.pod_delivered_at - rec.expected_delivery).total_seconds() / 3600.0
            over = max(0.0, late - (cfg.overrun_grace_minutes or 0) / 60.0)
            rec.write({'overrun_hours': round(over, 2)})
            if over > 0:
                rec.message_post(body='Delivered %.1f hour(s) after the expected time. A late charge of %s was added; '
                                      'a manager can waive it on this shipment.' % (over, '{:,.2f}'.format(rec.overrun_charge)))

    @api.depends('scheduled_start', 'expected_delivery', 'vehicle_id', 'company_id', 'weight', 'status')
    def _compute_available(self):
        Req = self.env['fleetops.shipment.request']
        Vehicle, Driver = self.env['fleetops.vehicle'], self.env['fleetops.driver']
        types = ['truck', 'van', 'bike']
        for rec in self:
            start, end = rec.scheduled_start, rec.expected_delivery
            if not start or not end or end <= start:
                rec.available_vehicle_ids = Vehicle
                rec.available_driver_ids = Driver
                rec.availability_notice = 'Set the start and delivery time first. Free vehicles and drivers appear once you do.'
                continue
            req = Req.new({'company_id': rec.company_id.id})
            vehicles = Vehicle
            for vt in types:
                vehicles |= req._get_available_vehicles(vt, start, end, rec.company_id)
            vehicles = vehicles.filtered(lambda v: v.status != 'maintenance' and (
                not rec.weight or not v.max_weight_capacity or v.max_weight_capacity >= rec.weight))
            origin = rec._origin
            own_confirmed = bool(origin and origin.status == 'confirmed')
            if own_confirmed:
                vehicles |= origin.vehicle_id
            driver_types = [rec.vehicle_id.vehicle_type] if rec.vehicle_id.vehicle_type else types
            drivers = Driver
            for vt in driver_types:
                drivers |= req._get_available_drivers(vt, start, end, rec.company_id)
            if own_confirmed:
                drivers |= origin.driver_id
            rec.available_vehicle_ids = vehicles
            rec.available_driver_ids = drivers
            if not vehicles:
                rec.availability_notice = 'No vehicle is free for this time window. Try different times.'
            elif not drivers:
                rec.availability_notice = 'No licensed driver is free for this window. Try different times or another vehicle type.'
            else:
                rec.availability_notice = '%d vehicle(s) and %d driver(s) are free for this window.' % (len(vehicles), len(drivers))

    def _assert_assignment_free(self):
        Req = self.env['fleetops.shipment.request']
        for rec in self:
            if not (rec.vehicle_id and rec.driver_id and rec.scheduled_start and rec.expected_delivery):
                continue
            req = Req.new({'company_id': rec.company_id.id})
            vt = rec.vehicle_id.vehicle_type
            if rec.vehicle_id not in req._get_available_vehicles(vt, rec.scheduled_start, rec.expected_delivery, rec.company_id):
                raise UserError('%s is not free for this time window. Pick another vehicle or change the schedule.' % rec.vehicle_id.name)
            if rec.driver_id not in req._get_available_drivers(vt, rec.scheduled_start, rec.expected_delivery, rec.company_id):
                raise UserError('%s is not free (or not licensed for a %s) in this window. Pick another driver.' % (rec.driver_id.name, vt))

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
        recs = super().create(vals_list)
        recs.filtered(lambda r: r.status == 'confirmed')._ensure_stops()
        return recs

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
                bad = [k for k in keys if k not in DELIVERED_EDITABLE and not (k in POD_FIELDS and not rec[k])]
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
        if vals.get('status') == 'in_transit' and 'started_at' not in vals:
            vals['started_at'] = fields.Datetime.now()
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
        if vals.get('status') == 'delivered':
            self._set_overrun()
        if vals.get('status') == 'confirmed':
            self._ensure_stops()
        if vals.get('status') in ('confirmed', 'in_transit', 'delivered'):
            self._notify_customer(vals['status'])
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

    def _ensure_stops(self):
        Stop = self.env['fleetops.stop'].sudo()
        for rec in self.sudo():
            if rec.stop_ids or not (rec.origin_id and rec.destination_id):
                continue
            if rec.origin_id == rec.destination_id:
                continue
            Stop.create([
                {'shipment_id': rec.id, 'sequence': 10, 'kind': 'pickup', 'location_id': rec.origin_id.id,
                 'weight': rec.weight, 'boxes': 0, 'leg_km': 0.0},
                {'shipment_id': rec.id, 'sequence': 20, 'kind': 'dropoff', 'location_id': rec.destination_id.id,
                 'weight': rec.weight, 'boxes': 0, 'leg_km': rec.distance_km, 'from_no': 1},
            ])

    def action_confirm(self):
        self._assert_assignment_free()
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

    def get_invoice_data(self):
        self.ensure_one()
        p = self._cost_parts()
        return {
            'number': 'INV-' + (self.name or '').replace('SHP-', ''),
            'date': self.pod_delivered_at or self.scheduled_start,
            'fuel': p['fuel'], 'rental': p['time'], 'discount_pct': round(p['discount'] * 100),
            'discount_amt': p['time'] * p['discount'], 'handling': p['handling'], 'subtotal': p['total'],
            'late': self.overrun_charge, 'late_hours': self.overrun_hours,
            'total': p['total'] + (self.overrun_charge if self.status == 'delivered' else 0.0),
        }

    @api.depends('vehicle_id.last_lat', 'vehicle_id.last_lng', 'vehicle_id.last_ping_at', 'status', 'company_id')
    def _compute_live(self):
        now = fields.Datetime.now()
        Config = self.env['fleetops.proof.config']
        for rec in self:
            rec.live_seen = rec.live_map_url = rec.live_embed_url = False
            v = rec.vehicle_id
            if rec.status != 'in_transit' or not v.last_ping_at or not (v.last_lat or v.last_lng):
                continue
            if Config._for_company(rec.company_id).tracking_mode == 'off':
                continue
            age = (now - v.last_ping_at).total_seconds() / 60.0
            if age > 120:
                rec.live_seen = 'Location not shared recently'
                continue
            rec.live_seen = 'Live now' if age < 1 else 'Last seen %d min ago' % age
            lat, lng, d = v.last_lat, v.last_lng, 0.01
            rec.live_map_url = 'https://www.openstreetmap.org/?mlat=%.6f&mlon=%.6f#map=15/%.6f/%.6f' % (lat, lng, lat, lng)
            rec.live_embed_url = ('https://www.openstreetmap.org/export/embed.html?bbox=%.6f%%2C%.6f%%2C%.6f%%2C%.6f'
                                  '&layer=mapnik&marker=%.6f%%2C%.6f' % (lng - d, lat - d, lng + d, lat + d, lat, lng))

    def _notify_customer(self, kind):
        import logging
        base = self.env['ir.config_parameter'].sudo().get_param('web.base.url', '')
        Config = self.env['fleetops.proof.config']
        for rec in self.sudo():
            try:
                cust = rec.customer_id
                if not cust:
                    continue
                cfg = Config._for_company(rec.company_id)
                link = '%s/fleet/my/shipments/%d' % (base, rec.id)
                if kind == 'confirmed':
                    subject = 'Your shipment %s is scheduled' % rec.name
                    text = 'Your shipment is scheduled to start on %s.' % rec.scheduled_start
                    sms = '%s: shipment %s is scheduled. Track it: %s' % (rec.company_id.name, rec.name, link)
                elif kind == 'in_transit':
                    subject = 'Your shipment %s is on its way' % rec.name
                    text = 'Your driver has started the trip. You can follow its progress online.'
                    sms = '%s: shipment %s is on its way. Track it: %s' % (rec.company_id.name, rec.name, link)
                else:
                    subject = 'Your shipment %s was delivered' % rec.name
                    text = 'Your shipment was delivered. The final amount is %s %s. You can download the invoice from the link below.' % (
                        '{:,.2f}'.format(rec.final_cost), rec.currency_id.name)
                    sms = '%s: shipment %s was delivered. Final amount %s %s. %s' % (
                        rec.company_id.name, rec.name, '{:,.2f}'.format(rec.final_cost), rec.currency_id.name, link)
                if cfg.notify_customers and cust.email:
                    body = ('<p>Hello %s,</p><p>%s</p><p><a href="%s">View your shipment</a></p><p>%s</p>'
                            % (cust.name, text, link, rec.company_id.name))
                    self.env['mail.mail'].sudo().create({'subject': subject, 'body_html': body,
                                                         'email_to': cust.email, 'auto_delete': True})
                if cfg.sms_enabled and cust.phone:
                    self.env['fleetops.sms']._queue(rec.company_id, cust.phone, sms, rec)
            except Exception:
                logging.getLogger(__name__).exception('Customer notification failed for %s', rec.name)


    eta_next = fields.Datetime(compute='_compute_eta')
    eta_final = fields.Datetime(compute='_compute_eta')
    eta_next_name = fields.Char(compute='_compute_eta')
    eta_delayed = fields.Boolean(compute='_compute_eta')
    payment_ids = fields.One2many('fleetops.payment', 'shipment_id', string='Payments')
    amount_paid = fields.Monetary(compute='_compute_payment', store=True, currency_field='currency_id')
    balance = fields.Monetary(compute='_compute_payment', store=True, currency_field='currency_id')
    payment_state = fields.Selection([('unpaid', 'Unpaid'), ('partial', 'Partly paid'), ('paid', 'Paid')],
                                     compute='_compute_payment', store=True)

    @api.depends('status', 'stop_ids.state', 'stop_ids.leg_km', 'stop_ids.sequence', 'expected_delivery', 'company_id')
    def _compute_eta(self):
        from datetime import timedelta
        Config = self.env['fleetops.proof.config']
        now = fields.Datetime.now()
        for rec in self:
            rec.eta_next = rec.eta_final = False
            rec.eta_next_name = False
            rec.eta_delayed = False
            if rec.status != 'in_transit':
                continue
            pending = rec.stop_ids.filtered(lambda s: s.state in ('pending', 'arrived', 'failed_wait')).sorted(
                lambda s: (s.sequence, s.id))
            if not pending:
                continue
            cfg = Config._for_company(rec.company_id)
            speed = max(cfg.avg_speed_kmh or 0.0, 5.0)
            dwell = timedelta(minutes=cfg.stop_minutes or 0)
            t, etas = now, []
            for s in pending:
                if s.state != 'arrived':
                    t += timedelta(hours=(s.leg_km or 0.0) / speed)
                etas.append(t)
                t += dwell
            has_distance = any((s.leg_km or 0.0) > 0 for s in pending)
            rec.eta_next_name = pending[0].location_id.name
            if has_distance:
                rec.eta_next = etas[0]
            final = etas[-1] if has_distance else (rec.expected_delivery or etas[-1])
            rec.eta_final = final
            if rec.expected_delivery:
                grace = timedelta(minutes=cfg.overrun_grace_minutes or 0)
                rec.eta_delayed = final > rec.expected_delivery + grace

    @api.depends('payment_ids.amount', 'final_cost')
    def _compute_payment(self):
        for rec in self:
            paid = sum(rec.payment_ids.mapped('amount'))
            rec.amount_paid = paid
            rec.balance = rec.final_cost - paid
            if rec.final_cost > 0 and paid >= rec.final_cost - 0.005:
                rec.payment_state = 'paid'
            elif paid > 0:
                rec.payment_state = 'partial'
            else:
                rec.payment_state = 'unpaid'

    def action_view_route(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'name': 'Route history', 'res_model': 'fleetops.vehicle.position',
                'views': [(False, 'list')], 'view_mode': 'list', 'domain': [('shipment_id', '=', self.id)], 'target': 'current'}
