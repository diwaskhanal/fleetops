from odoo import models, fields, api
from odoo.exceptions import ValidationError


class FleetopsShipmentRequest(models.Model):
    _name = 'fleetops.shipment.request'
    _description = 'Shipment Request'
    _inherit = ['mail.thread', 'fleetops.stop.mixin']
    _check_company_auto = True

    name = fields.Char(string='Reference', required=True, copy=False, readonly=True, default='New')
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)
    customer_id = fields.Many2one('fleetops.customer', string='Customer', required=True, tracking=True, check_company=True)
    vehicle_type = fields.Selection([
        ('bike', 'Motorcycle'),
        ('van', 'Van'),
        ('truck', 'Truck'),
    ], required=True, default='truck', tracking=True)
    busy_windows_notice = fields.Text(compute='_compute_busy_windows',
        help="Every currently confirmed/in-transit shipment and planned/in-progress maintenance "
             "job for this vehicle type, so you can pick a window that avoids them.")
    origin_id = fields.Many2one('fleetops.location', string='Origin', check_company=True)
    destination_id = fields.Many2one('fleetops.location', string='Destination', check_company=True)
    available_vehicle_ids = fields.Many2many('fleetops.vehicle', compute='_compute_availability',
        string='Available Vehicles')
    preferred_vehicle_id = fields.Many2one(
        'fleetops.vehicle', string='Preferred Vehicle', check_company=True,
        domain="[('id', 'in', available_vehicle_ids)]",
        help="Only vehicles actually free for your chosen window are listed here.")
    min_cargo_capacity = fields.Float(
        string='Min Cargo Capacity for This Type', compute='_compute_min_cargo_capacity',
        help="The smallest max-capacity among our vehicles of this type.")
    weight = fields.Float(string='Cargo Weight (kg)')
    stop_ids = fields.One2many('fleetops.stop', 'request_id', string='Stops')
    distance_km = fields.Float(string='Distance (km)')
    booked_days = fields.Integer(string='Booked Days', compute='_compute_duration', store=True)
    extra_hours = fields.Float(string='Extra Hours', compute='_compute_duration', store=True)
    scheduled_start = fields.Datetime(string='Book From', default=fields.Datetime.now, required=True, tracking=True)
    expected_delivery = fields.Datetime(string='Book Until', required=True, tracking=True)
    wished_driver_id = fields.Many2one('fleetops.driver', string='Driver asked for', check_company=True, copy=False,
                                       help="The customer would like this driver again. The manager decides.")
    notes = fields.Text()
    currency_id = fields.Many2one('res.currency')
    estimated_cost = fields.Monetary(compute='_compute_estimated_cost', store=True, currency_field='currency_id')
    availability_notice = fields.Char(compute='_compute_availability')
    is_available_ok = fields.Boolean(compute='_compute_availability')
    status = fields.Selection([
        ('submitted', 'Submitted'),
        ('approved', 'Approved'),
        ('rejected', 'Rejected'),
        ('cancelled', 'Cancelled'),
    ], default='submitted', tracking=True)
    approve_count = fields.Integer(copy=False)  # see fleetops.shipment.request.approve
    shipment_id = fields.Many2one('fleetops.shipment', string='Shipment', readonly=True, copy=False)

    @api.depends('scheduled_start', 'expected_delivery')
    def _compute_duration(self):
        for rec in self:
            if rec.scheduled_start and rec.expected_delivery and rec.expected_delivery > rec.scheduled_start:
                total_hours = (rec.expected_delivery - rec.scheduled_start).total_seconds() / 3600.0
                days = int(total_hours // 24)
                rec.booked_days = days
                rec.extra_hours = round(total_hours - days * 24, 2) if days else round(total_hours, 2)
            else:
                rec.booked_days = 0
                rec.extra_hours = 0.0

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
            cfg = self.env['fleetops.proof.config']._for_company(rec.company_id or self.env.company)
            rec.estimated_cost = cfg._price_parts(cfg._rates().get(rec.vehicle_type, {}), rec.weight, rec.distance_km,
                                                  rec.booked_days, rec.extra_hours)['total']

    @api.depends('vehicle_type')
    def _compute_busy_windows(self):
        Shipment = self.env['fleetops.shipment'].sudo()
        Maintenance = self.env['fleetops.maintenance'].sudo()
        for rec in self:
            lines = []
            ships = Shipment.search([
                ('company_id', '=', rec.company_id.id),
                ('vehicle_id.vehicle_type', '=', rec.vehicle_type),
                ('status', 'in', ('confirmed', 'in_transit')),
            ], order='scheduled_start')
            for s in ships:
                end = s.expected_delivery or 'open-ended'
                lines.append(f"{s.vehicle_id.name}: {s.scheduled_start} \u2192 {end}  ({s.name})")
            maints = Maintenance.search([
                ('vehicle_id.company_id', '=', rec.company_id.id),
                ('vehicle_id.vehicle_type', '=', rec.vehicle_type),
                ('status', 'in', ('planned', 'in_progress')),
            ], order='start_date')
            for m in maints:
                end = m.end_date or 'open-ended'
                lines.append(f"{m.vehicle_id.name}: {m.start_date} \u2192 {end}  (maintenance)")
            rec.busy_windows_notice = '\n'.join(lines) if lines else 'Nothing currently booked for this vehicle type.'

    @api.depends('vehicle_type', 'scheduled_start', 'expected_delivery')
    def _compute_availability(self):
        for rec in self:
            if not rec.scheduled_start or not rec.expected_delivery or rec.expected_delivery <= rec.scheduled_start:
                rec.available_vehicle_ids = [(5, 0, 0)]
                rec.availability_notice = 'Set a valid Book From / Book Until window to check availability.'
                rec.is_available_ok = False
                continue
            vehicles = rec._get_available_vehicles(rec.vehicle_type, rec.scheduled_start, rec.expected_delivery, rec.company_id)
            drivers = rec._get_available_drivers(rec.vehicle_type, rec.scheduled_start, rec.expected_delivery, rec.company_id)
            rec.available_vehicle_ids = [(6, 0, vehicles.ids)]
            label = dict(rec._fields['vehicle_type'].selection).get(rec.vehicle_type, rec.vehicle_type)
            if not vehicles:
                hint = rec._next_available_hint(rec.vehicle_type, rec.company_id, 'vehicle')
                msg = f"No {label.lower()}s available for this window."
                if hint:
                    msg += f" Next opening around {hint}."
                rec.availability_notice = msg
                rec.is_available_ok = False
            elif not drivers:
                rec.availability_notice = "Not bookable for this window right now."
                rec.is_available_ok = False
            else:
                rec.availability_notice = f"{len(vehicles)} {label.lower()}(s) available for this window."
                rec.is_available_ok = True

    @api.constrains('stop_ids')
    def _check_stops(self):
        self._validate_stops()

    @api.constrains('origin_id', 'destination_id', 'stop_ids')
    def _check_route_present(self):
        for rec in self:
            if not rec.stop_ids and not (rec.origin_id and rec.destination_id):
                raise ValidationError("Choose an origin and a destination, or add stops.")

    @api.constrains('distance_km', 'weight')
    def _check_non_negative(self):
        for rec in self:
            if rec.distance_km < 0 or rec.weight < 0:
                raise ValidationError("Distance and weight cannot be negative.")

    @api.constrains('scheduled_start', 'expected_delivery')
    def _check_schedule(self):
        for rec in self:
            if rec.scheduled_start and rec.expected_delivery and rec.expected_delivery < rec.scheduled_start:
                raise ValidationError("'Book Until' cannot be before 'Book From'.")

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            company = self.env['res.company'].browse(vals.get('company_id') or self.env.company.id)
            company._fleet_check_active()
            vals.setdefault('currency_id', self.env['fleetops.proof.config']._for_company(company).currency_id.id)
            if vals.get('name', 'New') == 'New':
                vals['name'] = self.env['ir.sequence'].next_by_code('fleetops.shipment.request') or 'New'
        return super().create(vals_list)

    def _get_available_vehicles(self, vehicle_type, start, end, company):
        Vehicle = self.env['fleetops.vehicle'].sudo()
        Shipment = self.env['fleetops.shipment'].sudo()
        Maintenance = self.env['fleetops.maintenance'].sudo()
        candidates = Vehicle.search([
            ('company_id', '=', company.id),
            ('vehicle_type', '=', vehicle_type),
        ])
        busy_ids = set()
        for v in candidates:
            if Shipment.search_count([('vehicle_id', '=', v.id)] + Shipment._busy_domain(start, end)):
                busy_ids.add(v.id)
                continue
            if Maintenance.search_count([
                ('vehicle_id', '=', v.id),
                ('status', 'in', ('planned', 'in_progress')),
                ('start_date', '<', end.date() if hasattr(end, 'date') else end),
                '|', ('end_date', '>', start.date() if hasattr(start, 'date') else start), ('end_date', '=', False),
            ]):
                busy_ids.add(v.id)
        return candidates.filtered(lambda v: v.id not in busy_ids)

    def _taken_vehicles(self, vehicle_type, start, end, company):
        """{vehicle id: why it cannot be chosen}. A booking that still waits for its answer keeps the vehicle it asks for."""
        start, end = fields.Datetime.to_datetime(start), fields.Datetime.to_datetime(end)
        every = self.env['fleetops.vehicle'].sudo().search([('company_id', '=', company.id), ('vehicle_type', '=', vehicle_type)])
        free = self._get_available_vehicles(vehicle_type, start, end, company)
        Shipment = self.env['fleetops.shipment'].sudo()
        booked = Shipment.search([('vehicle_id', 'in', every.ids)] + Shipment._busy_domain(start, end)).vehicle_id
        taken = {v.id: 'already booked' if v in booked else 'in the workshop' for v in every if v not in free or v.status == 'maintenance'}
        asked = self.sudo().search([('status', '=', 'submitted'), ('preferred_vehicle_id', 'in', every.ids), ('id', 'not in', self.ids),
                                    ('scheduled_start', '<', end), ('expected_delivery', '>', start)])
        for vehicle in asked.preferred_vehicle_id:
            taken.setdefault(vehicle.id, 'already booked')
        return taken

    @api.constrains('preferred_vehicle_id', 'vehicle_type', 'scheduled_start', 'expected_delivery')
    def _check_preferred_vehicle(self):
        for rec in self:
            vehicle = rec.preferred_vehicle_id
            if rec.status != 'submitted' or not vehicle or not rec.scheduled_start or not rec.expected_delivery:
                continue
            if vehicle.sudo().vehicle_type != rec.vehicle_type:
                raise ValidationError("%s is another type of vehicle. Choose one that fits the booking." % vehicle.sudo().name)
            why = rec._taken_vehicles(rec.vehicle_type, rec.scheduled_start, rec.expected_delivery, rec.company_id).get(vehicle.id)
            if why:
                raise ValidationError("%s is %s at these times. Choose another vehicle or other times." % (vehicle.sudo().name, why))

    def _last_trip(self, customer):
        """The latest delivery of this customer whose driver still works here."""
        return self.env['fleetops.shipment'].sudo().search([
            ('customer_id', '=', customer.id), ('status', '=', 'delivered'), ('driver_id.company_id', '=', customer.company_id.id)],
            order='expected_delivery desc, id desc', limit=1)

    def _get_available_drivers(self, vehicle_type, start, end, company):
        Driver = self.env['fleetops.driver'].sudo()
        Shipment = self.env['fleetops.shipment'].sudo()
        field_name = 'can_drive_%s' % vehicle_type
        candidates = Driver.search([
            ('company_id', '=', company.id),
            (field_name, '=', True),
        ])
        busy_ids = set()
        for d in candidates:
            if Shipment.search_count([('driver_id', '=', d.id)] + Shipment._busy_domain(start, end)):
                busy_ids.add(d.id)
        return candidates.filtered(lambda d: d.id not in busy_ids)

    def _next_available_hint(self, vehicle_type, company, kind):
        Shipment = self.env['fleetops.shipment'].sudo()
        domain = [
            ('status', 'in', ('draft', 'confirmed', 'in_transit')),
            ('company_id', '=', company.id),
            ('expected_delivery', '>', fields.Datetime.now()),
        ]
        if kind == 'vehicle':
            domain.append(('vehicle_id.vehicle_type', '=', vehicle_type))
        else:
            domain.append(('driver_id.can_drive_%s' % vehicle_type, '=', True))
        ships = Shipment.search(domain, order='expected_delivery asc', limit=1)
        return Shipment.with_user(self.env.user)._when(ships.expected_delivery) if ships else False

    def action_approve(self):
        self.ensure_one()
        if self.status != 'submitted':
            raise ValidationError("Only submitted requests can be approved.")
        if not self.scheduled_start or not self.expected_delivery:
            raise ValidationError("Set 'Book From' and 'Book Until' before approving.")

        vehicle_label = dict(self._fields['vehicle_type'].selection).get(self.vehicle_type, self.vehicle_type)
        vehicles = self._get_available_vehicles(self.vehicle_type, self.scheduled_start, self.expected_delivery, self.company_id)

        if self.preferred_vehicle_id:
            if self.preferred_vehicle_id not in vehicles:
                hint = self._next_available_hint(self.vehicle_type, self.company_id, 'vehicle')
                msg = f"{self.preferred_vehicle_id.name} isn't free for that window."
                if hint:
                    msg += f" The next {vehicle_label.lower()} should free up around {hint}."
                raise ValidationError(msg)
        elif not vehicles:
            hint = self._next_available_hint(self.vehicle_type, self.company_id, 'vehicle')
            msg = f"No {vehicle_label.lower()} is free for that window."
            if hint:
                msg += f" One should free up around {hint}."
            raise ValidationError(msg)

        drivers = self._get_available_drivers(self.vehicle_type, self.scheduled_start, self.expected_delivery, self.company_id)
        if not drivers:
            hint = self._next_available_hint(self.vehicle_type, self.company_id, 'driver')
            msg = f"No driver qualified for a {vehicle_label.lower()} is free for that window."
            if hint:
                msg += f" One should free up around {hint}."
            raise ValidationError(msg)

        default_vehicle = self.preferred_vehicle_id if self.preferred_vehicle_id else vehicles[:1]
        return {
            'type': 'ir.actions.act_window',
            'name': 'Assign Vehicle & Driver',
            'res_model': 'fleetops.shipment.request.approve',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_request_id': self.id,
                'default_vehicle_id': default_vehicle.id if default_vehicle else False,
            },
        }

    def action_reject(self):
        self.write({'status': 'rejected'})
