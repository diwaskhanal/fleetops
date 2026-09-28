import logging
import json

from odoo import fields, http
from odoo.exceptions import AccessError
from odoo.http import request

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
        if not value:
            return False
        return value.replace('T', ' ') + (':00' if len(value) == 16 else '')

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
        req = request.env['fleetops.shipment.request'].sudo().new({'company_id': company.id})
        vehicles = req._get_available_vehicles(vehicle_type, start, end, company)
        return [{'id': v.id, 'name': v.name, 'capacity': v.max_weight_capacity} for v in vehicles]

    def _compute_estimate(self, vehicle_type, weight, distance_km, start_str, end_str):
        from datetime import datetime
        FUEL_PRICE = 170.0
        HANDLING_RATE = 1.0
        DISCOUNT_TIERS = [(30, 0.20), (15, 0.15), (7, 0.10), (3, 0.05)]
        RATES = {
            'bike': {'fuel_efficiency': 35.0, 'daily_rate': 1500.0, 'hourly_rate': 150.0},
            'van':  {'fuel_efficiency': 12.0, 'daily_rate': 5000.0, 'hourly_rate': 500.0},
            'truck':{'fuel_efficiency': 8.0,  'daily_rate': 10000.0, 'hourly_rate': 1000.0},
        }
        rates = RATES.get(vehicle_type, RATES['truck'])
        fuel = (distance_km / rates['fuel_efficiency'] * FUEL_PRICE) if rates['fuel_efficiency'] else 0
        try:
            fmt = '%Y-%m-%dT%H:%M' if 'T' in (start_str or '') else '%Y-%m-%d %H:%M:%S'
            start_str_n = start_str[:16] if 'T' in start_str else start_str
            end_str_n   = end_str[:16]   if 'T' in end_str   else end_str
            s = datetime.strptime(start_str_n, fmt)
            e = datetime.strptime(end_str_n,   fmt)
            total_hours = max((e - s).total_seconds() / 3600, 0)
        except Exception:
            total_hours = 0
        days = int(total_hours // 24)
        extra_h = total_hours - days * 24
        time_charge = days * rates['daily_rate'] + extra_h * rates['hourly_rate']
        disc = next((p for d, p in DISCOUNT_TIERS if days >= d), 0)
        handling = weight * HANDLING_RATE
        return round(fuel + time_charge * (1 - disc) + handling, 2), days, round(extra_h, 2)

    @http.route('/fleet/my', type='http', auth='user', website=True)
    def portal_dashboard(self, **kw):
        customer = self._get_customer()
        Request = request.env['fleetops.shipment.request'].sudo()
        active = Request.search([('customer_id', '=', customer.id), ('status', 'in', ('submitted', 'approved'))], order='create_date desc', limit=5)
        past   = Request.search([('customer_id', '=', customer.id), ('status', 'in', ('rejected', 'cancelled'))], order='create_date desc', limit=5)
        total_spent = sum(r.estimated_cost for r in Request.search([('customer_id', '=', customer.id), ('status', '=', 'approved')]))
        currency = customer.company_id.currency_id
        return request.render('fleetops.portal_dashboard', {
            'customer': customer,
            'active': active,
            'past': past,
            'total_spent': total_spent,
            'currency': currency,
        })

    @http.route('/fleet/my/requests', type='http', auth='user', website=True)
    def my_requests(self, **kw):
        customer = self._get_customer()
        requests = request.env['fleetops.shipment.request'].sudo().search(
            [('customer_id', '=', customer.id)], order='create_date desc')
        return request.render('fleetops.portal_requests_list', {
            'requests': requests,
            'customer': customer,
        })

    @http.route('/fleet/my/requests/new', type='http', auth='user', website=True, methods=['GET'])
    def my_requests_new_form(self, **kw):
        customer = self._get_customer()
        locations = request.env['fleetops.location'].sudo().search([])
        return request.render('fleetops.portal_request_form', {
            'customer': customer,
            'locations': locations,
            'capacity': self._capacity_info(customer.company_id),
            'error': kw.get('error'),
        })

    @http.route('/fleet/my/requests/quote', type='http', auth='user', website=True, methods=['POST'], csrf=True)
    def my_requests_quote(self, **post):
        """Step 1 of 2: compute and show estimate. Nothing saved yet."""
        customer = self._get_customer()
        base = '/fleet/my/requests/new?error='
        try:
            origin_id      = int(post.get('origin_id') or 0)
            destination_id = int(post.get('destination_id') or 0)
            weight         = float(post.get('weight') or 0)
            distance_km    = float(post.get('distance_km') or 0)
        except ValueError:
            return request.redirect(base + 'invalid')

        vehicle_type   = post.get('vehicle_type')
        preferred_vid  = post.get('preferred_vehicle_id')
        start_str      = post.get('scheduled_start')
        end_str        = post.get('expected_delivery')
        notes          = post.get('notes', '')

        if not vehicle_type or not origin_id or not destination_id or weight <= 0 or distance_km < 0 or not start_str or not end_str:
            return request.redirect(base + 'invalid')
        if origin_id == destination_id:
            return request.redirect(base + 'same_location')

        start = self._parse_dt(start_str)
        end   = self._parse_dt(end_str)
        if not start or not end or end <= start:
            return request.redirect(base + 'bad_dates')

        capacity = self._capacity_info(customer.company_id)
        cap = capacity.get(vehicle_type, {})
        if cap.get('max') and weight > cap['max']:
            return request.redirect(base + 'too_heavy')

        estimate, booked_days, extra_hours = self._compute_estimate(vehicle_type, weight, distance_km, start_str, end_str)
        currency = customer.company_id.currency_id

        Location = request.env['fleetops.location'].sudo()
        origin      = Location.browse(origin_id)
        destination = Location.browse(destination_id)

        avail = self._available_vehicles_for_window(customer.company_id, vehicle_type, start, end)
        preferred = next((v for v in avail if str(v['id']) == str(preferred_vid)), None) if preferred_vid else None

        return request.render('fleetops.portal_request_quote', {
            'customer': customer,
            'vehicle_type': vehicle_type,
            'vehicle_type_label': dict(VEHICLE_TYPES).get(vehicle_type, vehicle_type),
            'origin': origin,
            'destination': destination,
            'weight': weight,
            'distance_km': distance_km,
            'start_str': start_str,
            'end_str': end_str,
            'notes': notes,
            'booked_days': booked_days,
            'extra_hours': extra_hours,
            'estimate': estimate,
            'currency': currency,
            'available_vehicles': avail,
            'preferred': preferred,
            'preferred_vid': preferred_vid or '',
        })

    @http.route('/fleet/my/requests/confirm', type='http', auth='user', website=True, methods=['POST'], csrf=True)
    def my_requests_confirm(self, **post):
        """Step 2 of 2: customer agreed to the price, create the request."""
        customer = self._get_customer()
        try:
            origin_id      = int(post.get('origin_id') or 0)
            destination_id = int(post.get('destination_id') or 0)
            weight         = float(post.get('weight') or 0)
            distance_km    = float(post.get('distance_km') or 0)
        except ValueError:
            return request.redirect('/fleet/my/requests/new?error=invalid')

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
                'notes':          notes,
            }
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
        return 'We have no %ss available right now.' % label.lower()
    if min_cap == max_cap:
        return 'Our %ss carry up to %.0f kg each.' % (label.lower(), max_cap)
    return ('%(count)d %(label)ss in our fleet, carrying between %(min)g and %(max)g kg each. '
            'Up to %(min)g kg is guaranteed with any of them.') % {
        'count': count, 'label': label.lower(), 'min': min_cap, 'max': max_cap}
