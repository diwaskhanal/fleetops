from markupsafe import Markup

from odoo import models, fields, api
from odoo.exceptions import ValidationError, UserError
from odoo.tools import format_datetime

MANAGER = 'fleetops.group_fleetops_manager,fleetops.group_can_trips'   # prices and payments are not shown to drivers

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
                     'weight', 'distance_km', 'booked_days', 'extra_hours', 'scheduled_start', 'stop_ids', 'company_id',
                     'currency_id', 'tax_percent'}
POD_FIELDS = {'pod_photo', 'pod_photo_filename', 'pod_received_by'}
CANCEL_FIELDS = {'cancel_reason', 'cancel_note', 'cancelled_by', 'cancelled_at'}
TECHNICAL_FIELDS = {'message_main_attachment_id', 'message_follower_ids', 'activity_ids', 'message_ids'}
DELIVERED_EDITABLE = {'overrun_waived', 'overrun_waive_reason', 'payment_ids'}


class FleetopsShipment(models.Model):
    _name = 'fleetops.shipment'
    _description = 'Shipment'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'fleetops.stop.mixin']
    _check_company_auto = True

    name = fields.Char(string='Reference', required=True, copy=False, readonly=True, default='New', tracking=True)
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)
    vehicle_id = fields.Many2one(
        'fleetops.vehicle', string='Vehicle', required=True, tracking=True, check_company=True,
        domain="[('status', '=', 'available')]")
    driver_id = fields.Many2one(
        'fleetops.driver', string='Driver', required=True, tracking=True, check_company=True)
    customer_id = fields.Many2one('fleetops.customer', string='Customer', tracking=True, check_company=True)
    origin_id = fields.Many2one('fleetops.location', string='Origin', check_company=True)
    destination_id = fields.Many2one('fleetops.location', string='Destination', check_company=True)
    weight = fields.Float(string='Cargo Weight (kg)', tracking=True)
    stop_ids = fields.One2many('fleetops.stop', 'shipment_id', string='Stops')
    started_at = fields.Datetime(string='Trip Started', readonly=True, copy=False)
    currency_id = fields.Many2one('res.currency')
    tax_percent = fields.Float(string='Tax (%)', copy=False, groups=MANAGER)
    tax_amount = fields.Monetary(string='Tax', compute='_compute_final_cost', store=True, currency_field='currency_id', groups=MANAGER)
    cost_fuel = fields.Monetary(compute='_compute_estimated_cost', store=True, currency_field='currency_id', groups=MANAGER)
    cost_time = fields.Monetary(compute='_compute_estimated_cost', store=True, currency_field='currency_id', groups=MANAGER)
    cost_handling = fields.Monetary(compute='_compute_estimated_cost', store=True, currency_field='currency_id', groups=MANAGER)
    cost_discount = fields.Float(compute='_compute_estimated_cost', store=True, groups=MANAGER)
    distance_km = fields.Float(string='Distance (km)', tracking=True)
    booked_days = fields.Integer(string='Booked Days', compute='_compute_duration', store=True)
    extra_hours = fields.Float(string='Extra Hours', compute='_compute_duration', store=True)
    duration_label = fields.Char(string='Duration', compute='_compute_duration_label')
    overrun_hours = fields.Float(string='Hours past schedule', readonly=True, copy=False)
    overrun_waived = fields.Boolean(string='Waive late charge', copy=False, tracking=True)
    overrun_waive_reason = fields.Char(string='Reason for waiving', copy=False)
    overrun_charge = fields.Monetary(string='Late Charge', compute='_compute_overrun_charge', store=True,
                                     currency_field='currency_id', groups=MANAGER)
    final_cost = fields.Monetary(string='Final Cost', compute='_compute_final_cost', store=True,
                                 currency_field='currency_id', groups=MANAGER)
    cost_breakdown = fields.Char(compute='_compute_cost_breakdown', groups=MANAGER)
    live_seen = fields.Char(compute='_compute_live')
    live_map_url = fields.Char(compute='_compute_live')
    available_vehicle_ids = fields.Many2many('fleetops.vehicle', compute='_compute_available', string='Free vehicles')
    available_driver_ids = fields.Many2many('fleetops.driver', compute='_compute_available', string='Free drivers')
    availability_notice = fields.Char(compute='_compute_available')
    scheduled_start = fields.Datetime(string='Scheduled Start', default=fields.Datetime.now, tracking=True)
    expected_delivery = fields.Datetime(string='Expected Delivery', tracking=True)
    estimated_cost = fields.Monetary(compute='_compute_estimated_cost', store=True, currency_field='currency_id', groups=MANAGER)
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
        ('draft', 'Planned'),
        ('confirmed', 'Confirmed'),
        ('in_transit', 'On the road'),
        ('delivered', 'Delivered'),
        ('cancelled', 'Cancelled'),
    ], default='draft', tracking=True, group_expand='_group_expand_status')

    def _compute_is_manager(self):
        is_mgr = self.env.user._fleetops_can('trips_edit')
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
                parts.append('%d day%s' % (rec.booked_days, '' if rec.booked_days == 1 else 's'))
            if rec.extra_hours:
                parts.append('%.1f h' % rec.extra_hours)
            rec.duration_label = ' '.join(parts) or 'Set the schedule'

    def _cost_parts(self):
        """Price of this trip with the vehicle's own rates and the company's current settings."""
        self.ensure_one()
        cfg = self.env['fleetops.proof.config']._for_company(self.company_id or self.env.company)
        vehicle = self.vehicle_id
        return cfg._price_parts(
            {'fuel_efficiency': vehicle.fuel_efficiency, 'daily_rate': vehicle.daily_rate, 'hourly_rate': vehicle.hourly_rate},
            self.weight, self.distance_km, self.booked_days, self.extra_hours)

    @api.depends('weight', 'distance_km', 'booked_days', 'extra_hours', 'vehicle_id')
    def _compute_estimated_cost(self):
        # Every part is stored, so an invoice still adds up after the company changes its prices.
        for rec in self:
            p = rec._cost_parts()
            rec.cost_fuel, rec.cost_time = p['fuel'], p['time']
            rec.cost_handling, rec.cost_discount = p['handling'], p['discount']
            rec.estimated_cost = p['total']

    @api.depends('estimated_cost', 'cost_fuel', 'cost_time', 'cost_handling', 'cost_discount', 'vehicle_id', 'tax_percent')
    def _compute_cost_breakdown(self):
        for rec in self:
            if not rec.vehicle_id:
                rec.cost_breakdown = 'Pick a vehicle to see the price.'
                continue
            text = 'Fuel %s + Rental %s' % ('{:,.0f}'.format(rec.cost_fuel), '{:,.0f}'.format(rec.cost_time))
            if rec.cost_discount:
                text += ' - %d%% long-booking discount' % round(rec.cost_discount * 100)
            text += ' + Handling %s' % '{:,.0f}'.format(rec.cost_handling)
            if rec.tax_percent:
                text += '. Tax of %g%% is added on the invoice.' % rec.tax_percent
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

    @api.depends('estimated_cost', 'overrun_charge', 'tax_percent')
    def _compute_final_cost(self):
        for rec in self:
            net = rec.estimated_cost + rec.overrun_charge
            rec.tax_amount = net * (rec.tax_percent or 0.0) / 100.0
            rec.final_cost = net + rec.tax_amount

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
                rec.message_post(body='Delivered %.1f hours after the expected time. A late charge of %s was added; '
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
            origin = rec._origin
            req = Req.with_context(skip_shipment_id=origin.id).new({'company_id': rec.company_id.id})   # its own booking does not count
            vehicles = Vehicle
            for vt in types:
                vehicles |= req._get_available_vehicles(vt, start, end, rec.company_id)
            vehicles = vehicles.filtered(lambda v: v.status != 'maintenance' and (
                not rec.weight or not v.max_weight_capacity or v.max_weight_capacity >= rec.weight))
            driver_types = [rec.vehicle_id.vehicle_type] if rec.vehicle_id.vehicle_type else types
            drivers = Driver
            for vt in driver_types:
                drivers |= req._get_available_drivers(vt, start, end, rec.company_id)
            rec.available_vehicle_ids = vehicles
            rec.available_driver_ids = drivers
            if not vehicles:
                rec.availability_notice = 'No vehicle is free for this time window. Try different times.'
            elif not drivers:
                rec.availability_notice = 'No licensed driver is free for this window. Try different times or another vehicle type.'
            else:
                rec.availability_notice = 'Free at this time: vehicles %d, drivers %d.' % (len(vehicles), len(drivers))

    def _assert_assignment_free(self):
        for rec in self:
            if not (rec.vehicle_id and rec.driver_id and rec.scheduled_start and rec.expected_delivery):
                continue
            rec._refuse_clash(rec.scheduled_start, rec.expected_delivery)
            req = self.env['fleetops.shipment.request'].with_context(skip_shipment_id=rec.id).new({'company_id': rec.company_id.id})
            vt = rec.vehicle_id.vehicle_type
            if rec.vehicle_id not in req._get_available_vehicles(vt, rec.scheduled_start, rec.expected_delivery, rec.company_id):
                raise UserError('%s has a maintenance job at this time. Choose another vehicle or other times.' % rec.vehicle_id.name)
            if rec.driver_id not in req._get_available_drivers(vt, rec.scheduled_start, rec.expected_delivery, rec.company_id):
                raise UserError('%s may not drive a %s. Choose another driver.' % (rec.driver_id.name, dict(rec.vehicle_id._fields['vehicle_type'].selection).get(vt, vt).lower()))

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

    @api.model
    def _busy_domain(self, start, end):
        """Trips that keep a vehicle or driver busy during this window."""
        start, end = fields.Datetime.to_datetime(start), fields.Datetime.to_datetime(end)
        now = fields.Datetime.now()
        still_going = [('expected_delivery', '>', start)]
        if start <= now:
            # A trip that runs late still has the vehicle, even after its planned end.
            still_going = ['|', ('status', '=', 'in_transit')] + still_going
        # A planned trip (draft) keeps its vehicle and driver too, as soon as it has an end.
        busy = ['|', ('status', 'in', ('confirmed', 'in_transit')), '&', ('status', '=', 'draft'), ('expected_delivery', '!=', False),
                ('scheduled_start', '<', end), '|', ('expected_delivery', '=', False)] + still_going
        skip = self.env.context.get('skip_shipment_id')
        return busy + [('id', '!=', skip)] if skip else busy

    def _when(self, moment):
        return format_datetime(self.env, moment, tz=self.env.user.tz or 'UTC', dt_format='d MMM, h:mm a')

    def _refuse_clash(self, start, end):
        """Stop with a clear sentence when the vehicle or the driver already has another trip in this window."""
        self.ensure_one()
        Shipment = self.sudo().with_context(skip_shipment_id=self.id)
        for field, who, other in (('vehicle_id', self.vehicle_id, 'vehicle'), ('driver_id', self.driver_id, 'driver')):
            mine = [(field, '=', who.id), ('id', '!=', self.id)]
            clash = who and Shipment.search(mine + Shipment._busy_domain(start, end), order='scheduled_start', limit=1)
            if not clash and self.status == 'in_transit':
                clash = Shipment.search(mine + [('status', '=', 'in_transit')], limit=1)
            if not clash:
                continue
            name = who.sudo().name
            if clash.status == 'in_transit':
                raise ValidationError("%s is still on the road with %s. Wait until that trip is delivered, or choose another %s." % (name, clash.name, other))
            until = ' to %s' % self._when(clash.expected_delivery) if clash.expected_delivery else ''
            raise ValidationError("%s is already booked for %s, from %s%s. Choose another %s or other times." % (
                name, clash.name, self._when(clash.scheduled_start), until, other))

    def _window_from_now(self):
        """The hours this trip needs when it leaves now. One that leaves early is also back early."""
        self.ensure_one()
        now = fields.Datetime.now()
        start, end = self.scheduled_start or now, self.expected_delivery or fields.Datetime.add(now, hours=1)
        return (now, now + (end - start)) if start > now else (start, end)

    def _start_problem(self):
        """Why this confirmed trip cannot leave right now, or an empty text."""
        self.ensure_one()
        try:
            self._refuse_clash(*self._window_from_now())
        except ValidationError as problem:
            return problem.args[0]
        return "%s is in the workshop. Choose another vehicle." % self.vehicle_id.sudo().name if self.vehicle_id.sudo().status == 'maintenance' else ''

    def _lock_for_booking(self):
        """Make simultaneous bookings of one vehicle or driver wait for each other. The second
        one then fails to update this counter, is retried by Odoo and sees the first booking."""
        for table, ids in (('fleetops_vehicle', self.vehicle_id.ids), ('fleetops_driver', self.driver_id.ids)):
            if ids:
                self.env.cr.execute(
                    'UPDATE %s SET booking_count = COALESCE(booking_count, 0) + 1 WHERE id IN %%s' % table, [tuple(sorted(ids))])

    @api.constrains('vehicle_id', 'driver_id', 'status', 'scheduled_start', 'expected_delivery')
    def _check_double_booking(self):
        # A reopened shipment may be edited first; it is checked again as soon as it is changed or confirmed.
        active = self.filtered(lambda r: r.status in ('confirmed', 'in_transit') or (
            r.status == 'draft' and r.expected_delivery and not self.env.context.get('fleetops_reopen')))
        if not active:
            return
        active._lock_for_booking()
        for rec in active.sudo():
            start = rec.scheduled_start or fields.Datetime.now()
            end = rec.expected_delivery or fields.Datetime.add(start, years=10)
            if rec.status == 'in_transit':
                start, end = rec._window_from_now()
            rec._refuse_clash(start, max(end, fields.Datetime.add(start, minutes=1)))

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
        companies = self.env['res.company'].browse(
            {vals.get('company_id') or self.env.company.id for vals in vals_list})
        for company in companies:
            company._fleet_check_can_add('shipments', sum(
                1 for v in vals_list if (v.get('company_id') or self.env.company.id) == company.id))
        for vals in vals_list:
            if vals.get('name', 'New') == 'New':
                vals['name'] = self.env['ir.sequence'].next_by_code('fleetops.shipment') or 'New'
            cfg = self.env['fleetops.proof.config']._for_company(
                self.env['res.company'].browse(vals.get('company_id') or self.env.company.id))
            vals.setdefault('currency_id', cfg.currency_id.id)
            vals.setdefault('tax_percent', cfg.tax_percent)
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
        if not self.env.su and not self.env.user._fleetops_can('trips_edit'):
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
        if {'origin_id', 'destination_id'} & set(vals) and 'route_line' not in vals:
            vals['route_line'] = False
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
        self.with_context(fleetops_reopen=True).write({'status': 'draft'})
        for rec in self:
            rec.message_post(body="Shipment is back in Draft.")

    def get_invoice_data(self):
        self.ensure_one()
        late = self.overrun_charge if self.status == 'delivered' else 0.0
        discount = self.cost_time * self.cost_discount
        return {
            'number': 'INV-' + (self.name or '').replace('SHP-', ''),
            'date': self.pod_delivered_at or self.scheduled_start,
            'fuel': self.cost_fuel, 'rental': self.cost_time, 'discount_pct': round(self.cost_discount * 100, 2),
            'discount_amt': discount, 'handling': self.cost_handling, 'subtotal': self.estimated_cost,
            'late': late, 'late_hours': self.overrun_hours, 'tax_pct': self.tax_percent, 'tax': self.tax_amount,
            'tax_name': self.env['fleetops.proof.config']._for_company(self.company_id).tax_name or 'Tax',
            'total': self.final_cost,
        }

    @api.depends('vehicle_id.last_lat', 'vehicle_id.last_lng', 'vehicle_id.last_ping_at', 'status', 'company_id')
    def _compute_live(self):
        now = fields.Datetime.now()
        Config = self.env['fleetops.proof.config']
        for rec in self:
            rec.live_seen = rec.live_map_url = False
            v = rec.vehicle_id
            if rec.status != 'in_transit' or not v.last_ping_at or not (v.last_lat or v.last_lng):
                continue
            if Config._for_company(rec.company_id).tracking_mode == 'off' or not rec.company_id._fleet_has_feature('tracking'):
                continue
            age = (now - v.last_ping_at).total_seconds() / 60.0
            if age > 120:
                rec.live_seen = 'Location not shared recently'
                continue
            rec.live_seen = 'Live now' if age < 1 else 'Last seen %d min ago' % age
            rec.live_map_url = 'https://www.openstreetmap.org/?mlat=%.6f&mlon=%.6f#map=15/%.6f/%.6f' % (
                v.last_lat, v.last_lng, v.last_lat, v.last_lng)

    def _map_data(self, with_trail=False):
        data = super()._map_data(with_trail=with_trail)
        if self.live_map_url:
            v = self.vehicle_id
            data['vehicle'] = {'lat': v.last_lat, 'lng': v.last_lng, 'name': v.name, 'seen': self.live_seen}
        if with_trail:
            points = self.env['fleetops.vehicle.position'].search_read(
                [('shipment_id', '=', self.id)], ['lat', 'lng'], order='recorded_at asc, id asc', limit=2000)
            data['trail'] = [[p['lat'], p['lng']] for p in points]
        return data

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
                    text = 'Your shipment was delivered. The final amount is %s. You can download the invoice and tell us how it went from the link below.' % (
                        rec.currency_id.format(rec.final_cost))
                    sms = '%s: shipment %s was delivered. Final amount %s. %s' % (
                        rec.company_id.name, rec.name, rec.currency_id.format(rec.final_cost), link)
                if cfg.notify_customers and cust.email:
                    body = (Markup('<p>Hello %s,</p><p>%s</p><p><a href="%s">View your shipment</a></p><p>%s</p>')
                            % (cust.name, text, link, rec.company_id.name))
                    self.env['mail.mail'].sudo().create({'subject': subject, 'body_html': body,
                                                         'email_to': cust.email, 'auto_delete': True})
                if cfg.sms_enabled and cust.phone and rec.company_id._fleet_has_feature('sms'):
                    self.env['fleetops.sms']._queue(rec.company_id, cust.phone, sms, rec)
            except Exception:
                logging.getLogger(__name__).exception('Customer notification failed for %s', rec.name)


    eta_next = fields.Datetime(compute='_compute_eta')
    eta_final = fields.Datetime(compute='_compute_eta')
    eta_next_name = fields.Char(compute='_compute_eta')
    eta_delayed = fields.Boolean(compute='_compute_eta')
    payment_ids = fields.One2many('fleetops.payment', 'shipment_id', string='Payments', groups=MANAGER)
    transaction_ids = fields.One2many('payment.transaction', 'fleetops_shipment_id', groups=MANAGER)
    expense_ids = fields.One2many('fleetops.expense', 'shipment_id', string='Trip costs', groups=MANAGER)
    amount_paid = fields.Monetary(compute='_compute_payment', store=True, currency_field='currency_id', groups=MANAGER)
    balance = fields.Monetary(compute='_compute_payment', store=True, currency_field='currency_id', groups=MANAGER)
    payment_state = fields.Selection([('unpaid', 'Unpaid'), ('partial', 'Partly paid'), ('paid', 'Paid')],
                                     compute='_compute_payment', store=True, groups=MANAGER)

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

    @api.depends('payment_ids.amount', 'payment_ids.state', 'final_cost')
    def _compute_payment(self):
        for rec in self:
            paid = sum(rec.payment_ids.filtered(lambda p: p.state != 'void').mapped('amount'))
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

    # ---------------- online payment ----------------
    def _online_payment_due(self):
        """What the customer can pay online right now; 0 when online payment is not possible."""
        self.ensure_one()
        cfg = self.env['fleetops.proof.config']._for_company(self.company_id)
        allowed = {'delivered': ('delivered',), 'confirmed': ('confirmed', 'in_transit', 'delivered')}
        if self.status not in allowed.get(cfg.online_payment, ()) or not self.company_id._fleet_has_feature('online_payments'):
            return 0.0
        # Money that has arrived but is not recorded on the shipment yet must not be asked for twice.
        waiting = self.sudo().transaction_ids.filtered(
            lambda t: t.operation not in ('refund', 'validation')
            and (t.state == 'authorized' or (t.state == 'done' and not t.is_post_processed)))
        return max(0.0, self.currency_id.round(self.balance - sum(waiting.mapped('amount'))))
