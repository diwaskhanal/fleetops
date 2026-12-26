import logging
import json
from datetime import datetime, timedelta

import pytz

from odoo import fields, http
from odoo.exceptions import AccessError, UserError
from odoo.http import request

from .admin_engine import many, user_zone
from .common import allow_attempt


_logger = logging.getLogger(__name__)

VEHICLE_TYPES = [('bike', 'Motorcycle'), ('van', 'Van'), ('truck', 'Truck')]


class FleetopsCustomerPortal(http.Controller):

    def _get_customer(self):
        customer = request.env['fleetops.customer'].sudo().search(
            [('user_id', '=', request.env.user.id)], limit=1)
        if not customer:
            raise AccessError("No customer profile linked to this account.")
        return customer

    def _parse_dt(self, value):
        """The time a person typed, in their own time zone, as the database keeps it. False when it is not a time."""
        try:
            local = datetime.strptime((value or '')[:16], self.DT_FMT)
        except ValueError:
            return False
        return pytz.timezone(user_zone()).localize(local).astimezone(pytz.utc).replace(tzinfo=None)

    def _capacity_info(self, company):
        """Per vehicle-type capacity info. Counts only vehicles not currently
        blocked by maintenance (status != maintenance)."""
        vehicles = request.env['fleetops.vehicle'].sudo().search([
            ('company_id', '=', company.id),
        ])
        result = {}
        for vt, label in VEHICLE_TYPES:
            of_type = vehicles.filtered(lambda v, t=vt: v.vehicle_type == t and v.status != 'maintenance')
            caps = [c for c in of_type.mapped('max_weight_capacity') if c]
            result[vt] = {
                'label': label,
                'count': len(of_type),
                'min': min(caps) if caps else 0,
                'max': max(caps) if caps else 0,
                'hint': _make_capacity_hint(len(of_type), min(caps) if caps else 0, max(caps) if caps else 0, label),
            }
        return result

    def _available_vehicles_for_window(self, company, vehicle_type, start, end):
        """Vehicles of this type that are free for the whole requested window."""
        if not start or not end:
            return []
        return [v for v in self._vehicles_for_window(company, vehicle_type, start, end) if not v['taken']]

    def _vehicles_for_window(self, company, vehicle_type, start, end):
        """All vehicles of this type, each with the reason when it cannot be chosen."""
        taken = request.env['fleetops.shipment.request'].sudo()._taken_vehicles(vehicle_type, start, end, company)
        return [{'id': v.id, 'name': v.name, 'capacity': v.max_weight_capacity, 'taken': taken.get(v.id, '')}
                for v in request.env['fleetops.vehicle'].sudo().search([('company_id', '=', company.id), ('vehicle_type', '=', vehicle_type)])]

    def _config(self, customer):
        return request.env['fleetops.proof.config']._for_company(customer.company_id)

    def _compute_estimate(self, customer, clean):
        """Price for the summary page: the same calculation the request itself uses."""
        start = datetime.strptime(clean['scheduled_start'][:16], self.DT_FMT)
        end = datetime.strptime(clean['expected_delivery'][:16], self.DT_FMT)
        hours = max((end - start).total_seconds() / 3600.0, 0.0)
        days = int(hours // 24)
        extra = round(hours - days * 24, 2)
        cfg = self._config(customer)
        total = cfg._price_parts(cfg._rates().get(clean['vehicle_type'], {}), clean['weight'], clean['distance_km'], days, extra)['total']
        return round(total, 2), days, extra

    def _direct_shipments(self, customer):
        Req = request.env['fleetops.shipment.request'].sudo()
        via_request = Req.search([('customer_id', '=', customer.id), ('shipment_id', '!=', False)]).mapped('shipment_id')
        return request.env['fleetops.shipment'].sudo().search(
            [('customer_id', '=', customer.id), ('id', 'not in', via_request.ids)], order='scheduled_start desc')

    @http.route('/fleet/my/shipments/<int:ship_id>/invoice', type='http', auth='user', website=True)
    def my_shipment_invoice(self, ship_id, **kw):
        customer = self._get_customer()
        ship = request.env['fleetops.shipment'].sudo().browse(ship_id)
        if not ship.exists() or ship.customer_id.id != customer.id or ship.status != 'delivered':
            return request.not_found()
        report = request.env.ref('fleetops.action_report_shipment_invoice').sudo()
        pdf, _fmt = report._render_qweb_pdf(report.report_name, [ship.id])
        return request.make_response(pdf, headers=[
            ('Content-Type', 'application/pdf'), ('Content-Length', len(pdf)),
            ('Content-Disposition', 'attachment; filename="Invoice-%s.pdf"' % ship.name)])

    @http.route('/fleet/my/shipments/<int:ship_id>', type='http', auth='user', website=True)
    def my_shipment_detail(self, ship_id, **kw):
        customer = self._get_customer()
        ship = request.env['fleetops.shipment'].sudo().browse(ship_id)
        if not ship.exists() or ship.customer_id.id != customer.id:
            return request.not_found()
        return request.render('fleetops.portal_shipment_detail', {'ship': ship})

    @http.route('/fleet/my/shipments/<int:ship_id>/rate', type='http', auth='user', website=True, methods=['POST'], csrf=True)
    def rate_shipment(self, ship_id, stars='', note='', **kw):
        customer = self._get_customer()
        ship = request.env['fleetops.shipment'].sudo().browse(ship_id).exists()
        if not ship or not customer or ship.customer_id != customer:
            return request.not_found()
        try:
            ship._rate(int(stars) if stars.isdigit() else 0, note)
        except UserError as exc:
            return request.render('fleetops.portal_shipment_detail', {'ship': ship, 'rate_error': str(exc)})
        return request.redirect('/fleet/my/shipments/%d#rate' % ship.id)

    @http.route('/fleet/my', type='http', auth='user', website=True)
    def portal_dashboard(self, **kw):
        customer = self._get_customer()
        Request = request.env['fleetops.shipment.request'].sudo()
        active = Request.search([('customer_id', '=', customer.id), ('status', 'in', ('submitted', 'approved'))], order='create_date desc', limit=5)
        past   = Request.search([('customer_id', '=', customer.id), ('status', 'in', ('rejected', 'cancelled'))], order='create_date desc', limit=5)
        total_spent = sum(r.estimated_cost for r in Request.search([('customer_id', '=', customer.id), ('status', '=', 'approved')]))
        currency = self._config(customer).currency_id
        return request.render('fleetops.portal_dashboard', {
            'direct': self._direct_shipments(customer),
            'customer': customer,
            'active': active,
            'past': past,
            'total_spent': total_spent,
            'currency': currency,
        })

    @http.route('/fleet/my/shipments/<int:ship_id>/map', type='http', auth='user', website=True, methods=['GET'], sitemap=False)
    def my_shipment_map(self, ship_id, **kw):
        ship = request.env['fleetops.shipment'].sudo().browse(ship_id).exists()
        if not ship or ship.customer_id != self._get_customer():
            return request.not_found()
        return request.make_json_response(ship._map_data(), headers=[('Cache-Control', 'no-store')])

    @http.route('/fleet/my/requests/<int:request_id>/map', type='http', auth='user', website=True, methods=['GET'], sitemap=False)
    def my_request_map(self, request_id, **kw):
        req = request.env['fleetops.shipment.request'].sudo().browse(request_id).exists()
        if not req or req.customer_id != self._get_customer():
            return request.not_found()
        return request.make_json_response((req.shipment_id or req)._map_data(), headers=[('Cache-Control', 'no-store')])

    MAX_PLACES = 100

    @http.route('/fleet/my/places', type='http', auth='user', website=True, methods=['POST'], csrf=True)
    def add_place(self, name='', address='', contact_name='', contact_phone='', lat='', lng='', **kw):
        customer = self._get_customer()
        Location = request.env['fleetops.location'].sudo()
        name = name.strip()[:80]
        try:
            lat, lng = float(lat), float(lng)
        except ValueError:
            lat = lng = None
        error = None
        if not name:
            error = 'Give the place a name.'
        elif lat is None or not (-90 <= lat <= 90 and -180 <= lng <= 180) or not (lat or lng):
            error = 'Tap the map to show where it is.'
        elif Location.search_count([('customer_id', '=', customer.id)]) >= self.MAX_PLACES:
            error = 'You have saved the maximum number of places. Remove some on your account page.'
        elif not allow_attempt('place', 60, 60):
            error = 'That is a lot of places at once. Please try again later.'
        if error:
            return request.make_json_response({'error': error})
        place = Location.create({
            'name': name, 'address': address.strip()[:200], 'contact_name': contact_name.strip()[:80],
            'contact_phone': contact_phone.strip()[:40], 'lat': lat, 'lng': lng,
            'company_id': customer.company_id.id, 'customer_id': customer.id})
        return request.make_json_response(self._place_json(place))

    @http.route('/fleet/my/distance', type='http', auth='user', website=True, methods=['GET'], sitemap=False)
    def distance(self, places='', **kw):
        customer = self._get_customer()
        Location = request.env['fleetops.location'].sudo()
        ids = [int(p) for p in places.split(',')[:10] if p.isdigit()]
        found = Location.search([('id', 'in', ids)] + Location._portal_domain(customer))
        route = [Location.browse(i) for i in ids if i in found.ids]
        if len(route) < 2 or len(route) != len(ids) or not all(p.has_position for p in route):
            return request.make_json_response({'legs': []})
        # Looking around on the booking page must not use up the company's requests to Google.
        calm = request.env['fleetops.rate.limit'].sudo()._allow('distance_preview', customer.id, 30, 60)
        return request.make_json_response(request.env['fleetops.routing']._route(
            [(p.lat, p.lng) for p in route], customer.company_id if calm else None))

    @http.route('/fleet/my/requests', type='http', auth='user', website=True)
    def my_requests(self, **kw):
        customer = self._get_customer()
        requests = request.env['fleetops.shipment.request'].sudo().search(
            [('customer_id', '=', customer.id)], order='create_date desc')
        return request.render('fleetops.portal_requests_list', {
            'direct': self._direct_shipments(customer),
            'requests': requests,
            'customer': customer,
        })

    DT_FMT = '%Y-%m-%dT%H:%M'
    FORM_KEYS = ['scheduled_start', 'expected_delivery', 'vehicle_type', 'preferred_vehicle_id',
                 'origin_id', 'destination_id', 'weight', 'distance_km', 'notes', 'stops_json', 'same_driver']

    # Used by the form JS to list vehicles that are free for the chosen window
    @http.route('/fleet/my/availability', type='http', auth='user', website=True, methods=['GET'])
    def availability(self, vehicle_type='truck', scheduled_start='', expected_delivery='', **kw):
        customer = self._get_customer()
        start = self._parse_dt(scheduled_start)
        end = self._parse_dt(expected_delivery)
        every = []
        if start and end and end > start and vehicle_type in dict(VEHICLE_TYPES):
            try:
                every = self._vehicles_for_window(customer.company_id, vehicle_type, start, end)
            except Exception:
                _logger.exception('Availability lookup failed')
        return request.make_json_response({
            'vehicles': [v for v in every if not v['taken']], 'taken': [{'name': v['name'], 'why': v['taken']} for v in every if v['taken']]})

    MAX_STOPS = 10

    def _parse_stops(self, post):
        raw = (post.get('stops_json') or '').strip()
        if not raw:
            return [], []
        try:
            data = json.loads(raw)
        except ValueError:
            return [], ['Your stops could not be read. Please re-enter them.']
        if not isinstance(data, list) or not data:
            return [], []
        errors = []
        if len(data) > self.MAX_STOPS:
            errors.append('You can add at most %d stops.' % self.MAX_STOPS)
        if len(data) < 2:
            errors.append('Add at least one pickup and one drop-off.')
        allowed = set(request.env['fleetops.location'].sudo().search(
            request.env['fleetops.location']._portal_domain(self._get_customer())).ids)
        stops = []
        running = 0.0
        for i, row in enumerate(data[:self.MAX_STOPS]):
            label = 'Stop %d' % (i + 1)
            try:
                loc = int(row.get('location_id') or 0)
                weight = float(row.get('weight') or 0)
                boxes = int(float(row.get('boxes') or 0))
                leg = float(row.get('leg_km') or 0)
                from_no = int(row.get('from_no') or 0)
            except (ValueError, TypeError, AttributeError):
                errors.append('%s: please check the numbers.' % label)
                continue
            kind = row.get('kind') if row.get('kind') in ('pickup', 'dropoff') else 'pickup'
            if loc not in allowed:
                errors.append('%s: please select a location.' % label)
            if weight <= 0:
                errors.append('%s: weight must be greater than 0 kg.' % label)
            if boxes < 0 or leg < 0:
                errors.append('%s: boxes and distance cannot be negative.' % label)
            if i == 0:
                leg = 0.0
            if stops and loc and stops[-1]['location_id'] == loc:
                errors.append('%s is the same location as the previous stop.' % label)
            running += weight if kind == 'pickup' else -weight
            if running < -0.01:
                errors.append('%s drops off more than the vehicle is carrying at that point.' % label)
            stops.append({'sequence': (i + 1) * 10, 'kind': kind, 'location_id': loc, 'weight': weight,
                          'boxes': boxes, 'leg_km': leg, 'from_no': from_no if kind == 'dropoff' else 0,
                          'note': (str(row.get('note') or '')).strip()[:200]})
        if stops:
            if stops[0]['kind'] != 'pickup':
                errors.append('The first stop must be a pickup.')
            if stops[-1]['kind'] != 'dropoff':
                errors.append('The last stop must be a drop-off.')
            picks = [i for i, s in enumerate(stops) if s['kind'] == 'pickup']
            weight_in, boxes_in = {}, {}
            for i, s in enumerate(stops):
                if s['kind'] != 'dropoff':
                    continue
                n = s['from_no']
                if len(picks) == 1 and not n:
                    n = s['from_no'] = picks[0] + 1
                if n < 1 or n > len(stops) or stops[n - 1]['kind'] != 'pickup' or n - 1 >= i:
                    errors.append('Stop %d: choose which earlier pickup this cargo comes from.' % (i + 1))
                    continue
                weight_in[n - 1] = weight_in.get(n - 1, 0.0) + s['weight']
                boxes_in[n - 1] = boxes_in.get(n - 1, 0) + s['boxes']
            for p in picks:
                got = weight_in.get(p, 0.0)
                if abs(got - stops[p]['weight']) > 0.01:
                    errors.append('Stop %d (pickup) carries %.2f kg, but the drop-offs linked to it add up to %.2f kg.' % (
                        p + 1, stops[p]['weight'], got))
                if boxes_in.get(p) and stops[p]['boxes'] and boxes_in[p] != stops[p]['boxes']:
                    errors.append('Stop %d (pickup) has %d box(es), but its drop-offs add up to %d.' % (
                        p + 1, stops[p]['boxes'], boxes_in[p]))
        return stops, errors

    # Returns (list_of_error_messages, cleaned_values)
    def _validate(self, customer, post):
        errors = []
        labels = dict(VEHICLE_TYPES)
        vt = post.get('vehicle_type')
        label = labels.get(vt, 'vehicle').lower()

        def num(key, cast):
            try:
                value = cast(post.get(key) or 0)
                return value if abs(value) < 1e9 else 0   # also refuses "nan" and "inf"
            except (ValueError, OverflowError):
                return 0

        stops, stop_errors = self._parse_stops(post)
        errors.extend(stop_errors)
        route = None
        if stops and not stop_errors:
            places = request.env['fleetops.location'].sudo().browse([s['location_id'] for s in stops])
            if all(p.has_position for p in places):
                # Known positions: our own distance counts, not the number sent by the browser.
                route = request.env['fleetops.routing']._route(
                    [(p.lat, p.lng) for p in places], self._get_customer().company_id)
                for stop, km in zip(stops, [0.0] + route['legs']):
                    stop['leg_km'] = km
        if stops:
            post = dict(post)
            post.update({
                'origin_id': stops[0]['location_id'],
                'destination_id': stops[-1]['location_id'],
                'weight': sum(s['weight'] for s in stops if s['kind'] == 'pickup'),
                'distance_km': sum(s['leg_km'] for s in stops[1:]),
            })
        origin_id = num('origin_id', int)
        dest_id = num('destination_id', int)
        if not stops:
            allowed = request.env['fleetops.location'].sudo().search(request.env['fleetops.location']._portal_domain(customer)).ids
            origin_id = origin_id if origin_id in allowed else 0
            dest_id = dest_id if dest_id in allowed else 0
        pref_id = num('preferred_vehicle_id', int)
        weight = num('weight', float)
        distance = num('distance_km', float)
        start_raw = post.get('scheduled_start') or ''
        end_raw = post.get('expected_delivery') or ''

        if vt not in labels:
            errors.append('Please select a vehicle type.')

        start_dt = end_dt = None
        try:
            start_dt = datetime.strptime(start_raw[:16], self.DT_FMT)
        except ValueError:
            errors.append('Please choose a valid "From" date and time.')
        try:
            end_dt = datetime.strptime(end_raw[:16], self.DT_FMT)
        except ValueError:
            errors.append('Please choose a valid "Until" date and time.')

        dates_ok = False
        if start_dt and end_dt:
            if self._parse_dt(start_raw) < fields.Datetime.now() - timedelta(minutes=5):
                errors.append('"From" cannot be in the past.')
            elif end_dt <= start_dt:
                errors.append('"Until" must be after "From".')
            else:
                dates_ok = True

        if not origin_id or not dest_id:
            errors.append('Please select both an origin and a destination.')
        elif origin_id == dest_id and not stops:
            errors.append('Origin and destination cannot be the same.')
        if weight <= 0:
            errors.append('Cargo weight must be greater than 0 kg.')
        if distance <= 0:
            errors.append('Distance must be greater than 0 km.')

        weight_ok = weight > 0 and vt in labels
        if weight_ok:
            cap = self._capacity_info(customer.company_id).get(vt) or {}
            if not cap.get('count'):
                errors.append('We currently have no %ss in service.' % label)
                weight_ok = False
            elif cap.get('max') and weight > cap['max']:
                errors.append('%.0f kg is too heavy: our largest %s carries up to %.0f kg. '
                              'Reduce the weight or choose a bigger vehicle type.' % (weight, label, cap['max']))
                weight_ok = False

        if dates_ok and weight_ok:
            try:
                avail = self._available_vehicles_for_window(
                    customer.company_id, vt, self._parse_dt(start_raw), self._parse_dt(end_raw))
            except Exception:
                _logger.exception('Availability check failed')
                avail = None
            if avail is not None:
                if not avail:
                    errors.append('No %ss are available between your selected dates. '
                                  'Try different dates or another vehicle type.' % label)
                elif not [v for v in avail if (v['capacity'] or 0) >= weight]:
                    errors.append('The %ss free in this window cannot carry %.0f kg. '
                                  'Reduce the weight, change the dates, or pick another type.' % (label, weight))
                elif pref_id:
                    pv = next((v for v in avail if v['id'] == pref_id), None)
                    if not pv:
                        errors.append('Your preferred vehicle is not free for these dates. '
                                      'Pick another one or choose "No preference".')
                    elif (pv['capacity'] or 0) < weight:
                        errors.append('Your preferred vehicle carries only %.0f kg, less than your cargo.' % pv['capacity'])

        clean = {
            'vehicle_type': vt, 'origin_id': origin_id, 'destination_id': dest_id,
            'preferred_vehicle_id': pref_id, 'weight': weight, 'distance_km': distance,
            'scheduled_start': start_raw, 'expected_delivery': end_raw, 'notes': post.get('notes', ''),
            'stops': stops, 'route': route,
        }
        return errors, clean

    def _render_form(self, customer, prefill=None, errors=None, error=None):
        capacity = self._capacity_info(customer.company_id)
        cfg = self._config(customer)
        Location = request.env['fleetops.location'].sudo()
        config = {
            'price': {'rates': cfg._rates(), 'fuel': cfg.fuel_price, 'handling': cfg.handling_rate, 'tiers': cfg._tiers(),
                      'symbol': cfg.currency_id.symbol, 'before': cfg.currency_id.position == 'before'},
            'tiles': request.env['fleetops.routing']._tiles(),
            'locations': [self._place_json(p) for p in Location.search(Location._portal_domain(customer))],
            'prefill': {k: (prefill or {}).get(k, '') or '' for k in self.FORM_KEYS},
            'csrf': request.csrf_token(),
        }
        return request.render('fleetops.portal_request_form', {
            'last_trip': request.env['fleetops.shipment.request']._last_trip(customer),
            'customer': customer, 'capacity': capacity, 'overrun_pct': cfg.overrun_cap_pct,
            'config_json': json.dumps(config), 'errors': errors or [], 'error': error})

    def _place_json(self, place):
        return {'id': place.id, 'name': place.name, 'lat': place.lat, 'lng': place.lng,
                'mapped': place.has_position, 'mine': bool(place.customer_id)}

    @http.route('/fleet/my/requests/new', type='http', auth='user', website=True,
                methods=['GET', 'POST'], csrf=True)
    def my_requests_new_form(self, **kw):
        customer = self._get_customer()
        is_get = request.httprequest.method == 'GET'
        return self._render_form(customer, kw, error=kw.get('error') if is_get else None)

    @http.route('/fleet/my/requests/quote', type='http', auth='user', website=True, methods=['POST'], csrf=True)
    def my_requests_quote(self, **post):
        # Step 1 of 2: validate, then show the summary. Nothing is saved yet.
        customer = self._get_customer()
        errors, c = self._validate(customer, post)
        if errors:
            return self._render_form(customer, post, errors)
        estimate, booked_days, extra_hours = self._compute_estimate(customer, c)
        Location = request.env['fleetops.location'].sudo()
        stops_view = [dict(s, location=Location.browse(s['location_id']).name,
                           from_name=(Location.browse(c['stops'][s['from_no'] - 1]['location_id']).name if s.get('from_no') else ''))
                      for s in c['stops']]
        pref = request.env['fleetops.vehicle'].sudo().browse(c['preferred_vehicle_id']) \
            if c['preferred_vehicle_id'] else None
        hidden = dict((k, post.get(k, '')) for k in self.FORM_KEYS)
        return request.render('fleetops.portal_request_quote', {
            'vehicle_type_label': dict(VEHICLE_TYPES).get(c['vehicle_type']),
            'origin': Location.browse(c['origin_id']),
            'destination': Location.browse(c['destination_id']),
            'weight': c['weight'], 'distance_km': c['distance_km'],
            'start_txt': c['scheduled_start'].replace('T', ' '),
            'end_txt': c['expected_delivery'].replace('T', ' '),
            'same_driver': bool(post.get('same_driver')), 'notes': c['notes'], 'booked_days': booked_days, 'extra_hours': extra_hours,
            'currency': self._config(customer).currency_id, 'tax_percent': self._config(customer).tax_percent,
            'tax_name': self._config(customer).tax_name, 'route_source': c['route'] and c['route']['source'],
            'estimate': estimate, 'preferred': pref, 'hidden': hidden, 'stops_view': stops_view,
            'overrun_pct': request.env['fleetops.proof.config']._for_company(customer.company_id).overrun_cap_pct,
        })

    @http.route('/fleet/my/requests/confirm', type='http', auth='user', website=True, methods=['POST'], csrf=True)
    def my_requests_confirm(self, **post):
        """Step 2 of 2: customer agreed to the price, create the request."""
        customer = self._get_customer()
        errors, _clean = self._validate(customer, post)
        if errors:
            return self._render_form(customer, post, errors)
        try:
            origin_id      = int(post.get('origin_id') or 0)
            destination_id = int(post.get('destination_id') or 0)
            weight         = float(post.get('weight') or 0)
            distance_km    = float(post.get('distance_km') or 0)
        except ValueError:
            return request.redirect('/fleet/my/requests/new?error=invalid')

        if not _clean.get('stops'):
            origin_id, destination_id = _clean['origin_id'], _clean['destination_id']
        if _clean.get('stops'):
            origin_id, destination_id = _clean['origin_id'], _clean['destination_id']
            weight, distance_km = _clean['weight'], _clean['distance_km']
        vehicle_type   = post.get('vehicle_type')
        preferred_vid  = post.get('preferred_vehicle_id')
        start          = self._parse_dt(post.get('scheduled_start'))
        end            = self._parse_dt(post.get('expected_delivery'))
        notes          = post.get('notes', '')

        try:
            vals = {
                'customer_id':    customer.id,
                'company_id':     customer.company_id.id,
                'vehicle_type':   vehicle_type,
                'origin_id':      origin_id,
                'destination_id': destination_id,
                'weight':         weight,
                'distance_km':    distance_km,
                'scheduled_start':  start,
                'expected_delivery': end,
                'notes':          notes[:2000],
            }
            if post.get('same_driver'):
                vals['wished_driver_id'] = request.env['fleetops.shipment.request']._last_trip(customer).driver_id.id
            if _clean.get('route'):
                vals.update({'route_line': _clean['route']['line'], 'route_source': _clean['route']['source']})
            if _clean.get('stops'):
                vals['stop_ids'] = [(0, 0, {
                    'sequence': s['sequence'], 'kind': s['kind'], 'location_id': s['location_id'],
                    'weight': s['weight'], 'boxes': s['boxes'], 'leg_km': s['leg_km'], 'note': s['note'], 'from_no': s.get('from_no') or 0,
                }) for s in _clean['stops']]
            if preferred_vid:
                try:
                    vals['preferred_vehicle_id'] = int(preferred_vid)
                except ValueError:
                    pass
            new_req = request.env['fleetops.shipment.request'].sudo().create(vals)
        except Exception:
            _logger.exception('Customer portal request confirmation failed')
            return request.redirect('/fleet/my/requests/new?error=invalid')
        return request.redirect('/fleet/my/requests/%s' % new_req.id)

    @http.route('/fleet/my/requests/<int:request_id>', type='http', auth='user', website=True)
    def my_request_detail(self, request_id, **kw):
        customer = self._get_customer()
        req = request.env['fleetops.shipment.request'].sudo().browse(request_id)
        if not req.exists() or req.customer_id.id != customer.id:
            return request.not_found()
        return request.render('fleetops.portal_request_detail', {'req': req})


def _make_capacity_hint(count, min_cap, max_cap, label):
    if not count:
        return 'No %s is free right now.' % label.lower()
    if min_cap == max_cap or min_cap == 0:
        return 'We have %s. Each carries up to %s kg.' % (many(count, label.lower()), '{:,.0f}'.format(max_cap))
    return 'We have %s. The largest carries %s kg. Up to %s kg fits in any of them.' % (
        many(count, label.lower()), '{:,.0f}'.format(max_cap), '{:,.0f}'.format(min_cap))
