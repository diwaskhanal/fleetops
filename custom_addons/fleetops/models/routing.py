import logging
import math

import requests

from odoo import api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

# Roads are longer than a straight line. Used when no road routing server is set up.
DEFAULT_ROAD_FACTOR = 1.3
OSM_TILES = 'https://tile.openstreetmap.org/{z}/{x}/{y}.png'
OSM_CREDIT = '© OpenStreetMap contributors'
GOOGLE_ROUTES = 'https://routes.googleapis.com/directions/v2:computeRoutes'
GOOGLE_MAX_POINTS = 27   # start, end and 25 stops in between


def straight_line_km(a, b):
    """Distance in km between two (lat, lng) points over the surface of the earth."""
    lat1, lng1, lat2, lng2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = (math.sin((lat2 - lat1) / 2) ** 2
         + math.cos(lat1) * math.cos(lat2) * math.sin((lng2 - lng1) / 2) ** 2)
    return 2 * 6371.0088 * math.asin(min(1.0, math.sqrt(h)))


def best_order(points, needs):
    """Shortest visiting order that starts at points[0].

    :param points: list of (lat, lng)
    :param needs: {drop-off index: pickup index}; a pickup always comes before its drop-offs
    :return: (list of indexes, total km). Exact: a route has 10 stops at most, and branches
             that are already longer than the best route found so far are cut off.
    """
    size = len(points)
    km = [[straight_line_km(a, b) for b in points] for a in points]
    best = [None, float('inf')]

    def visit(path, seen, length):
        if length >= best[1]:
            return
        if len(path) == size:
            best[0], best[1] = list(path), length
            return
        here = path[-1]
        options = [i for i in range(size) if i not in seen and needs.get(i, 0) in seen]
        for i in sorted(options, key=lambda o: km[here][o]):
            visit(path + [i], seen | {i}, length + km[here][i])

    if size:
        visit([0], {0}, 0.0)
    return best[0] or [], (0.0 if best[1] == float('inf') else best[1])


class FleetopsRouting(models.AbstractModel):
    _name = 'fleetops.routing'
    _description = 'Distances and Routes'

    @api.model
    def _tiles(self):
        """Map background. A busy installation should use its own or a paid tile server."""
        param = self.env['ir.config_parameter'].sudo()
        return {'url': param.get_param('fleetops.tile_url') or OSM_TILES,
                'credit': param.get_param('fleetops.tile_credit') or OSM_CREDIT}

    @api.model
    def _google_legs(self, points, key):
        """Road distance of each leg in km from Google. Only positions are sent, no names or addresses."""
        def place(p):
            return {'location': {'latLng': {'latitude': p[0], 'longitude': p[1]}}}
        res = requests.post(GOOGLE_ROUTES, timeout=6, json={
            'origin': place(points[0]), 'destination': place(points[-1]), 'intermediates': [place(p) for p in points[1:-1]],
            'travelMode': 'DRIVE', 'routingPreference': 'TRAFFIC_UNAWARE',
        }, headers={'X-Goog-Api-Key': key, 'X-Goog-FieldMask': 'routes.legs.distanceMeters'})
        res.raise_for_status()
        # Google leaves distanceMeters out when it is 0.
        legs = [round(leg.get('distanceMeters', 0) / 1000.0, 1) for leg in res.json()['routes'][0]['legs']]
        if len(legs) != len(points) - 1:
            raise ValueError('unexpected answer')
        return legs

    @api.model
    def _google_route(self, points, company):
        """The company's own Google account, when it is switched on. False: use the normal way."""
        config = self.env['fleetops.proof.config']._for_company(company)
        if not config.google_distances or not config.google_key or len(points) > GOOGLE_MAX_POINTS:
            return False
        # Google may charge for each request, so a company can never go over its own daily limit.
        if not self.env['fleetops.rate.limit'].sudo()._allow('google_routes', company.id, config.google_daily_limit, 1440):
            _logger.info('Google distances: daily limit reached for company %s', company.id)
            return False
        try:
            legs = self._google_legs(points, config.google_key)
        except Exception as exc:
            _logger.warning('Google distances are not available for company %s: %s', company.id, type(exc).__name__)
            return False
        # Google does not allow its route line on another map, so the map shows straight lines.
        return {'legs': legs, 'line': [list(p) for p in points], 'source': 'google'}

    @api.model
    def _route(self, points, company=None):
        """Distance of each leg and the line to draw for a list of (lat, lng) points."""
        if len(points) < 2:
            return {'legs': [], 'line': [list(p) for p in points], 'source': 'estimate'}
        google = company and self._google_route(points, company)
        if google:
            return google
        param = self.env['ir.config_parameter'].sudo()
        # Only the platform administrator can set this address (it is a system parameter).
        server = (param.get_param('fleetops.routing_url') or '').rstrip('/')
        if server:
            try:
                path = ';'.join('%.6f,%.6f' % (lng, lat) for lat, lng in points)
                res = requests.get('%s/route/v1/driving/%s' % (server, path),
                                   params={'overview': 'simplified', 'geometries': 'geojson'}, timeout=6)
                res.raise_for_status()
                route = res.json()['routes'][0]
                return {'legs': [round(leg['distance'] / 1000.0, 1) for leg in route['legs']],
                        'line': [[lat, lng] for lng, lat in route['geometry']['coordinates']], 'source': 'road'}
            except Exception as exc:
                _logger.warning('Road routing is not available, using an estimate: %s', type(exc).__name__)
        try:
            factor = float(param.get_param('fleetops.road_factor') or DEFAULT_ROAD_FACTOR)
        except ValueError:
            factor = DEFAULT_ROAD_FACTOR
        return {'legs': [round(straight_line_km(a, b) * factor, 1) for a, b in zip(points, points[1:])],
                'line': [list(p) for p in points], 'source': 'estimate'}


class FleetopsStopMixin(models.AbstractModel):
    _inherit = 'fleetops.stop.mixin'

    route_line = fields.Json(copy=False)
    route_source = fields.Selection([('road', 'Road distance'), ('google', 'Road distance from Google'), ('estimate', 'Estimate from the map')],
                                    string='Distance based on', readonly=True, copy=False)

    def _ordered_stops(self):
        self.ensure_one()
        return self.stop_ids.sorted(lambda s: (s.sequence, s.id))

    def _route_places(self):
        """Places in visiting order. Without stops this is simply origin and destination."""
        self.ensure_one()
        if self.stop_ids:
            return [s.location_id for s in self._ordered_stops()]
        return [p for p in (self.origin_id, self.destination_id) if p]

    def _check_route_editable(self):
        for rec in self:
            if rec.status not in ('draft', 'confirmed', 'submitted'):
                raise UserError("The route can no longer be changed.")

    def _missing_positions(self):
        return ', '.join(dict.fromkeys(p.name for p in self._route_places() if not p.has_position))

    def action_calculate_distances(self):
        """Fill in every distance from the positions on the map."""
        self._check_route_editable()
        for rec in self:
            missing = rec._missing_positions()
            if missing:
                raise UserError("Set the position on the map first for: %s." % missing)
            rec._apply_route()
        return True

    def _apply_route(self):
        self.ensure_one()
        places = self._route_places()
        route = self.env['fleetops.routing']._route([(p.lat, p.lng) for p in places], self.company_id)
        if self.stop_ids:
            for stop, km in zip(self._ordered_stops(), [0.0] + route['legs']):
                if stop.leg_km != km:
                    stop.leg_km = km
        elif route['legs']:
            self.distance_km = route['legs'][0]
        self.write({'route_line': route['line'], 'route_source': route['source']})

    def action_suggest_order(self):
        """Put the stops in the shortest order. The first stop stays first."""
        self.ensure_one()
        self._check_route_editable()
        self.company_id._fleet_require_feature('route_planning')
        stops = self._ordered_stops()
        if len(stops) < 3:
            raise UserError("There is nothing to reorder: a route needs at least 3 stops.")
        missing = self._missing_positions()
        if missing:
            raise UserError("Set the position on the map first for: %s." % missing)
        pickups = [i for i, s in enumerate(stops) if s.kind == 'pickup']
        needs = {}
        for i, stop in enumerate(stops):
            if stop.kind == 'dropoff':
                linked = [p for p in pickups if stops[p] == stop.pickup_id]
                needs[i] = linked[0] if linked else pickups[0]
        points = [(s.location_id.lat, s.location_id.lng) for s in stops]
        before = sum(straight_line_km(a, b) for a, b in zip(points, points[1:]))
        order, after = best_order(points, needs)
        if after < before - 0.05:
            commands = [(1, stops[i].id, {'sequence': (pos + 1) * 10}) for pos, i in enumerate(order)]
            self.write({'stop_ids': commands})
            text = "Stops reordered: about %d%% shorter." % round((1 - after / before) * 100)
        else:
            text = "The stops are already in the shortest order."
        self._apply_route()
        return {'type': 'ir.actions.client', 'tag': 'display_notification',
                'params': {'message': text, 'type': 'success', 'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'}}}

    def _map_data(self, with_trail=False):
        """What the map shows. Never contains phone numbers, prices or other trips."""
        self.ensure_one()
        stops = self._ordered_stops()
        rows = [{'place': s.location_id, 'kind': s.kind, 'state': s.state} for s in stops] or [
            {'place': p, 'kind': kind, 'state': 'pending'}
            for p, kind in ((self.origin_id, 'pickup'), (self.destination_id, 'dropoff')) if p]
        data = {'tiles': self.env['fleetops.routing']._tiles(), 'stops': [], 'line': [], 'vehicle': False, 'trail': []}
        for number, row in enumerate(rows, 1):
            if row['place'].has_position:
                data['stops'].append({'n': number, 'kind': row['kind'], 'state': row['state'],
                                      'name': row['place'].name, 'lat': row['place'].lat, 'lng': row['place'].lng})
        data['line'] = self.route_line or [[s['lat'], s['lng']] for s in data['stops']]
        data['missing'] = self._missing_positions()
        return data

    def get_map_data(self):
        """For the map on the form screens of managers and owners."""
        self.ensure_one()
        self.check_access('read')
        return self._map_data(with_trail=self.env.user.has_group('fleetops.group_fleetops_manager'))

    @api.onchange('stop_ids', 'origin_id', 'destination_id')
    def _onchange_clear_route_line(self):
        for rec in self:
            rec.route_line = False
