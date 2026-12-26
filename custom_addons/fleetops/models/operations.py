"""Who loads the cargo, what kind of delivery it is, which vehicle and driver fit best, and how well things go."""
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

from .routing import straight_line_km

ON_TIME_GRACE = timedelta(minutes=30)
FUEL_ALARM = 0.75   # below this share of the expected km per litre, somebody should have a look


class FleetopsLoader(models.Model):
    _name = 'fleetops.loader'
    _description = 'Loading Crew Member'
    _order = 'name, id'

    name = fields.Char(required=True)
    phone = fields.Char()
    photo = fields.Image(max_width=512, max_height=512)
    job = fields.Selection([('loader', 'Loader'), ('leader', 'Team leader'), ('forklift', 'Forklift driver'), ('keeper', 'Warehouse keeper')], default='loader', required=True)
    place_id = fields.Many2one('fleetops.location', string='Works at', index=True)
    shift = fields.Char(string='Working hours')
    since = fields.Date(string='With you since')
    note = fields.Char()
    active = fields.Boolean(default=True)
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company, index=True)

    @api.constrains('place_id', 'company_id')
    def _check_place(self):
        for rec in self:
            if rec.place_id.company_id and rec.place_id.company_id != rec.company_id:
                raise ValidationError("Choose one of your own places.")

    @api.model
    def _named(self, company, name):
        """The crew member with this name; a new one when the driver typed a name we do not know."""
        name = ' '.join((name or '').split())[:80]
        if not name:
            return self.browse()
        found = self.sudo().search([('company_id', '=', company.id), ('name', '=ilike', name.replace('\\', '').replace('%', '').replace('_', r'\_'))], limit=1)
        return found or self.sudo().create({'name': name, 'company_id': company.id})


class FleetopsStop(models.Model):
    _inherit = 'fleetops.stop'

    loader_ids = fields.Many2many('fleetops.loader', string='Loaded by', copy=False)
    boxes_counted = fields.Integer(string='Boxes counted', copy=False, help='What the driver counted at this stop.')
    boxes_differ = fields.Boolean(compute='_compute_boxes_differ', store=True)

    @api.depends('boxes', 'boxes_counted')
    def _compute_boxes_differ(self):
        for rec in self:
            rec.boxes_differ = bool(rec.boxes and rec.boxes_counted and rec.boxes != rec.boxes_counted)

    def _alert_boxes(self):
        """The driver counted something else than what was planned: somebody should look at it."""
        for rec in self.filtered('boxes_differ'):
            ship = rec.shipment_id.sudo()
            text = '%s: %d box(es) planned, %d counted.' % (rec.display_name, rec.boxes, rec.boxes_counted)
            ship.message_post(body=text)
            for user in rec._manager_users():
                ship.activity_schedule('mail.mail_activity_data_todo', date_deadline=fields.Date.context_today(rec),
                                       summary='Check the boxes of %s' % ship.name, note=text, user_id=user.id)


class FleetopsStopMixin(models.AbstractModel):
    _inherit = 'fleetops.stop.mixin'

    delivery_type = fields.Selection([('city', 'Within the city'), ('intercity', 'Between cities')], string='Delivery type',
                                     compute='_compute_delivery_type', store=True, index=True)
    boxes = fields.Integer(string='Boxes', compute='_compute_boxes', store=True)

    @api.depends('distance_km', 'company_id')
    def _compute_delivery_type(self):
        limits = {}
        for rec in self:
            company = rec.company_id or self.env.company
            if company.id not in limits:
                limits[company.id] = self.env['fleetops.proof.config']._for_company(company).city_limit_km
            rec.delivery_type = ('city' if rec.distance_km <= limits[company.id] else 'intercity') if rec.distance_km else False

    @api.depends('stop_ids.boxes', 'stop_ids.kind')
    def _compute_boxes(self):
        for rec in self:
            rec.boxes = sum(rec.stop_ids.filtered(lambda s: s.kind == 'pickup').mapped('boxes'))


class FleetopsProofConfig(models.Model):
    _inherit = 'fleetops.proof.config'

    city_limit_km = fields.Float(string='Trips up to this many km are within the city', default=30.0)

    @api.constrains('city_limit_km')
    def _check_city_limit(self):
        for rec in self:
            if rec.city_limit_km < 0:
                raise ValidationError("The distance cannot be negative.")

    def write(self, vals):
        res = super().write(vals)
        if 'city_limit_km' in vals:
            for model in ('fleetops.shipment', 'fleetops.shipment.request'):
                Model = self.env[model].sudo()
                records = Model.search([('company_id', 'in', self.company_id.ids)])
                self.env.add_to_compute(Model._fields['delivery_type'], records)
                records._recompute_recordset(['delivery_type'])
        return res


class FleetopsShipment(models.Model):
    _inherit = 'fleetops.shipment'

    rating = fields.Integer(string='Customer rating', copy=False, readonly=True, aggregator='avg')
    rating_note = fields.Char(string='What the customer said', copy=False, readonly=True)
    rated_at = fields.Datetime(copy=False, readonly=True)

    def _rate(self, stars, note):
        """From the customer's own page, after delivery."""
        self.ensure_one()
        if self.status != 'delivered':
            raise UserError("You can rate a delivery once it has arrived.")
        if stars not in (1, 2, 3, 4, 5):
            raise UserError("Choose one to five stars.")
        self.sudo().write({'rating': stars, 'rating_note': (note or '').strip()[:500] or False, 'rated_at': fields.Datetime.now()})


class FleetopsMatcher(models.AbstractModel):
    """Puts free vehicles and drivers in a sensible order and says why, in words."""
    _name = 'fleetops.matcher'
    _description = 'Vehicle and Driver Suggestions'

    @api.model
    def _expired(self, field, records):
        """Those whose insurance, permit or licence has run out."""
        found = self.env['fleetops.document'].sudo().search([(field, 'in', records.ids), ('expiry_date', '<', fields.Date.context_today(self))])
        newer = self.env['fleetops.document'].sudo().search([(field, 'in', records.ids), ('expiry_date', '>=', fields.Date.context_today(self))])
        renewed = {(d[field].id, d.doc_type) for d in newer}
        return {d[field].id for d in found if (d[field].id, d.doc_type) not in renewed}

    @api.model
    def _vehicles(self, vehicles, weight, start, place):
        """[(vehicle, why)], best first. The smallest one that fits, close to the pickup, with valid papers."""
        expired, rows = self._expired('vehicle_id', vehicles), []
        now = fields.Datetime.now()
        for v in vehicles.sudo():
            room = v.max_weight_capacity
            if room and weight and room < weight:
                continue
            share = weight / room if room and weight else 0
            why = ['holds {:,.0f} kg'.format(room) + (', %d%% full' % round(share * 100) if share >= 0.01 else '')] if room else []
            score = (1 - share) * 100
            here = (v.last_lat, v.last_lng) if v.last_ping_at and now - v.last_ping_at < timedelta(hours=24) and start and start - now < timedelta(hours=24) else None
            if not here:
                last = self.env['fleetops.shipment'].sudo().search(
                    [('vehicle_id', '=', v.id), ('status', 'in', ('confirmed', 'in_transit', 'delivered')), ('expected_delivery', '<=', start or now)],
                    order='expected_delivery desc', limit=1).destination_id
                here = (last.lat, last.lng) if last.has_position else None
            if here and place and place.has_position:
                km = straight_line_km(here, (place.lat, place.lng))
                score += min(km, 300) / 5
                why.append('at the pickup' if km < 3 else 'about %d km away' % round(km))
            if v.id in expired:
                score += 500
                why.append('papers have run out')
            rows.append((score, v.id, v, ', '.join(why)))
        return [(v.with_env(self.env), why) for _score, _id, v, why in sorted(rows, key=lambda r: r[:2])]

    @api.model
    def _drivers(self, drivers, vehicle, start):
        """[(driver, why)], best first. The usual driver of the vehicle, otherwise who has the least to do that week."""
        expired, rows = self._expired('driver_id', drivers), []
        start = start or fields.Datetime.now()
        busy = dict(self.env['fleetops.shipment'].sudo()._read_group(
            [('driver_id', 'in', drivers.ids), ('status', '!=', 'cancelled'), ('scheduled_start', '>=', start - timedelta(days=7)),
             ('scheduled_start', '<=', start + timedelta(days=7))], ['driver_id'], ['__count']))
        busy = {d.id: n for d, n in busy.items()}
        for d in drivers.sudo():
            trips = busy.get(d.id, 0)
            why = ['%d trip%s around that time' % (trips, '' if trips == 1 else 's')]
            score = trips
            if vehicle and vehicle.driver_id.id == d.id:
                score -= 3
                why.insert(0, 'usually drives this vehicle')
            if d.id in expired:
                score += 500
                why.append('licence has run out')
            rows.append((score, d.id, d, ', '.join(why)))
        return [(d.with_env(self.env), why) for _score, _id, d, why in sorted(rows, key=lambda r: r[:2])]

    @api.model
    def _best(self, company, start, end, weight, place, vehicle=None, driver=None):
        """(vehicle, driver, sentence) for a trip. What is given already stays."""
        Request = self.env['fleetops.shipment.request']
        types = [vehicle.vehicle_type] if vehicle else [t[0] for t in self.env['fleetops.vehicle']._fields['vehicle_type'].selection]
        free = self.env['fleetops.vehicle']
        for kind in types:
            free |= Request._get_available_vehicles(kind, start, end, company)
        free = free.filtered(lambda v: v.status != 'maintenance')
        options = [(vehicle, '')] if vehicle else self._vehicles(free, weight, start, place)
        for option, why in options:
            drivers = Request._get_available_drivers(option.vehicle_type, start, end, company)
            if driver:
                if driver not in drivers:
                    continue
                return option, driver, why and '%s: %s.' % (option.sudo().name, why)
            ranked = self._drivers(drivers, option, start)
            if ranked:
                chosen, reason = ranked[0]
                return option, chosen, ' '.join(filter(None, [why and '%s: %s.' % (option.sudo().name, why), '%s: %s.' % (chosen.sudo().name, reason)]))
        raise UserError("No vehicle that fits this cargo is free together with a driver at this time. Try other times, or choose them yourself.")


class FleetopsExpense(models.Model):
    _inherit = 'fleetops.expense'

    km_per_litre = fields.Float(string='Km per litre', compute='_compute_fuel_check')
    fuel_check = fields.Char(string='Fuel use', compute='_compute_fuel_check')
    fuel_odd = fields.Boolean(compute='_compute_fuel_check')

    @api.depends('category', 'litres', 'odometer_km', 'vehicle_id', 'state')
    def _compute_fuel_check(self):
        """Compares this fill-up with the one before it. Both need litres and the odometer."""
        for rec in self:
            rec.km_per_litre, rec.fuel_check, rec.fuel_odd = 0, False, False
            if rec.category != 'fuel':
                continue
            if not (rec.litres and rec.odometer_km):
                rec.fuel_check = 'Litres and odometer are needed to check this'
                continue
            before = self.sudo().search([
                ('vehicle_id', '=', rec.vehicle_id.id), ('category', '=', 'fuel'), ('state', '!=', 'rejected'), ('litres', '>', 0),
                ('odometer_km', '>', 0), ('odometer_km', '<', rec.odometer_km), ('id', '!=', rec._origin.id or rec.id or 0)], order='odometer_km desc', limit=1)
            if not before:
                rec.fuel_check = 'First fill-up, nothing to compare yet'
                continue
            use, normal = (rec.odometer_km - before.odometer_km) / rec.litres, rec.vehicle_id.sudo().fuel_efficiency
            rec.km_per_litre = round(use, 1)
            rec.fuel_odd = bool(normal and use < normal * FUEL_ALARM)
            rec.fuel_check = '%.1f km per litre' % use + (', expected about %.10g' % normal if normal else '') + (' (more fuel than normal)' if rec.fuel_odd else '')

    def _checks(self):
        """What somebody should look at before saying yes: [(state, sentence)] with state ok, look or none."""
        self.ensure_one()
        rows = [('ok', 'There is a photo of the receipt') if self.receipt else ('look', 'No photo of the receipt')]
        if self.category != 'fuel':
            if self.shipment_id:
                rows.append(('ok', 'Belongs to trip %s' % self.shipment_id.sudo().name))
            return rows
        price = self.env['fleetops.proof.config']._for_company(self.company_id).fuel_price
        if self.litres:
            paid = self.amount / self.litres
            text = '%s per litre' % self.currency_id.format(paid)
            if price and abs(paid - price) > price * 0.15:
                rows.append(('look', '%s, your fuel price is %s' % (text, self.currency_id.format(price))))
            else:
                rows.append(('ok', '%s, a normal price' % text) if price else ('none', text))
        else:
            rows.append(('look', 'The litres are missing'))
        if self.fuel_odd:
            rows.append(('look', 'Used more fuel than normal: %.1f km per litre' % self.km_per_litre))
        elif self.km_per_litre:
            rows.append(('ok', 'Normal fuel use: %.1f km per litre' % self.km_per_litre))
        return rows

    def _update_odometer(self):
        """A checked fill-up also keeps the service plan up to date. Large jumps are more likely a typing mistake."""
        for rec in self:
            vehicle = rec.vehicle_id.sudo()
            if rec.state == 'approved' and 0 < rec.odometer_km - vehicle.odometer_km <= 3000:
                vehicle.odometer_km = rec.odometer_km

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        records._update_odometer()
        return records

    def write(self, vals):
        res = super().write(vals)
        if {'state', 'odometer_km'} & set(vals):
            self._update_odometer()
        return res


class FleetopsInsight(models.AbstractModel):
    """Numbers for the reports of one company. Reads with the rights of the signed-in person."""
    _name = 'fleetops.insight'
    _description = 'Report Numbers'

    @api.model
    def _trips(self, since, extra=()):
        return self.env['fleetops.shipment'].search([
            ('company_id', '=', self.env.company.id), ('status', '=', 'delivered'), ('pod_delivered_at', '>=', since)] + list(extra))

    @api.model
    def _on_time(self, trip):
        return not trip.expected_delivery or trip.pod_delivered_at <= trip.expected_delivery + ON_TIME_GRACE

    @api.model
    def _summary(self, trips):
        """What a group of delivered trips has in common."""
        rated = [t.rating for t in trips if t.rating]
        drops = trips.stop_ids.filtered(lambda s: s.kind == 'dropoff')
        boxes = sum(s.boxes_counted or s.boxes for s in drops if s.state == 'done') or sum(trips.mapped('boxes'))
        return {
            'trips': len(trips), 'km': sum(trips.mapped('distance_km')), 'boxes': boxes,
            'income': sum(t.final_cost - t.tax_amount for t in trips),
            'on_time': round(100 * sum(1 for t in trips if self._on_time(t)) / len(trips)) if trips else None,
            'problems': len(trips.stop_ids.filtered('fail_reason')),
            'rating': round(sum(rated) / len(rated), 1) if rated else None, 'ratings': len(rated)}

    @api.model
    def _group(self, trips, key, label):
        groups = {}
        for trip in trips:
            groups[key(trip)] = groups.get(key(trip), trip.browse()) | trip
        rows = [dict(self._summary(found), label=label(found[0]), id=getattr(k, 'id', 0)) for k, found in groups.items()]
        return sorted(rows, key=lambda r: (-r['trips'], r['label']))

    @api.model
    def _drivers(self, since):
        return self._group(self._trips(since), lambda t: t.driver_id, lambda t: t.driver_id.name)

    @api.model
    def _deliveries(self, since):
        trips = self._trips(since)
        kinds = dict(trips._fields['delivery_type'].selection)
        crew = {}
        for stop in trips.stop_ids.filtered('loader_ids'):
            for person in stop.loader_ids:
                row = crew.setdefault(person.id, {'label': person.name, 'pickups': 0, 'boxes': 0})
                row['pickups'] += 1
                row['boxes'] += stop.boxes_counted or stop.boxes
        return {
            'all': self._summary(trips),
            'types': self._group(trips, lambda t: t.delivery_type or '', lambda t: kinds.get(t.delivery_type, 'Distance not known')),
            'routes': self._group(trips, lambda t: (t.origin_id.id, t.destination_id.id), lambda t: '%s to %s' % (t.origin_id.name, t.destination_id.name))[:10],
            'customers': self._group(trips, lambda t: t.customer_id, lambda t: t.customer_id.name or 'No customer')[:10],
            'crew': sorted(crew.values(), key=lambda r: -r['pickups'])}

    @api.model
    def _fuel(self, since, vehicles=None):
        """Per vehicle: km per litre between the first and the last fill-up of the period."""
        domain = [('company_id', '=', self.env.company.id), ('category', '=', 'fuel'), ('state', '=', 'approved'), ('date', '>=', since)]
        if vehicles is not None:
            domain.append(('vehicle_id', 'in', vehicles.ids))
        rows = []
        for vehicle, bills in self.env['fleetops.expense']._read_group(domain, ['vehicle_id'], ['id:recordset']):
            fills = bills.filtered(lambda b: b.litres and b.odometer_km).sorted('odometer_km')
            km = fills[-1].odometer_km - fills[0].odometer_km if len(fills) > 1 else 0
            litres = sum(fills[1:].mapped('litres'))
            use, normal = (km / litres if km and litres else 0), vehicle.fuel_efficiency
            rows.append({'id': vehicle.id, 'label': vehicle.name, 'fills': len(bills), 'litres': sum(bills.mapped('litres')), 'amount': sum(bills.mapped('amount')),
                         'km': km, 'use': round(use, 1), 'normal': normal, 'per_km': sum(fills[1:].mapped('amount')) / km if km else 0,
                         'odd': bool(use and normal and use < normal * FUEL_ALARM)})
        return sorted(rows, key=lambda r: (not r['odd'], -r['amount']))
