from odoo import http
from odoo.http import request
from odoo.tools import format_datetime

from .admin import FleetopsAdmin
from .admin_engine import has_role, picture, user_zone, words_domain
from .platform import FleetopsPlatform

NO_STORE = [('Cache-Control', 'no-store')]


class FleetopsTopBar(http.Controller):
    """The search box and the bell, on every page and for every role."""

    def _engine(self):
        """The office or the team that runs the service. Nothing for drivers and customers."""
        user = request.env.user
        if any(has_role(user, r) for r in ('manager', 'marketing', 'custom')):
            return FleetopsAdmin()
        return FleetopsPlatform() if has_role(user, 'platform') else None

    # ---------------- bell ----------------
    @http.route('/fleet/bell/count', type='http', auth='user', website=True, methods=['GET'], sitemap=False)
    def count(self, **kw):
        user, engine = request.env.user, self._engine()
        waiting = engine._waiting() if engine else 0
        chats = request.env['fleetops.chat'].sudo()._unread(user)
        return request.make_json_response({'total': sum(chats.values()), 'chats': chats, 'waiting': waiting,
                                           'bell': request.env['fleetops.notice']._count(user, waiting)}, headers=NO_STORE)

    @http.route('/fleet/bell', type='http', auth='user', website=True, methods=['GET'], sitemap=False)
    def bell(self, **kw):
        user, engine = request.env.user, self._engine()
        Chat, Notice = request.env['fleetops.chat'].sudo(), request.env['fleetops.notice'].sudo()
        unread = Chat._unread(user)
        notices = Notice.search([('user_id', '=', user.id)], limit=12)
        news = [{'icon': n.icon, 'text': n.text, 'note': n.note, 'url': n.url, 'new': not n.seen,
                 'when': format_datetime(request.env, n.create_date, tz=user_zone(), dt_format='d MMM, h:mm a')} for n in notices]
        page = request.render('fleetops.bell_panel', {
            'waiting': engine._waiting_rows() if engine else [], 'in_all': engine._waiting() if engine else 0, 'news': news,
            'chats': [{'url': '/fleet/chat/%d' % c.id, 'text': c._title(user), 'note': c.last_line_id.body[:80], 'count': unread[c.id]} for c in Chat.browse(unread)[:5]]}, headers=NO_STORE)
        page.flatten()
        Notice.search([('user_id', '=', user.id), ('seen', '=', False)]).seen = True
        return page

    # ---------------- search ----------------
    def _own_trips(self, q):
        """Drivers find their trips, customers their bookings and deliveries. Read by the system, so only with their own id in the filter."""
        env, user = request.env, request.env.user
        places = ['name', 'origin_id.name', 'destination_id.name']

        def rows(records, url):
            return [{'url': url % r.id, 'pic': picture(r, r.vehicle_type if 'vehicle_type' in r._fields else r.vehicle_id.vehicle_type),
                     'title': '%s to %s' % (r.origin_id.name, r.destination_id.name), 'sub': r.name} for r in records]
        Ship = env['fleetops.shipment'].sudo()
        if user._get_fleetops_role() == 'driver':
            found = Ship.search([('driver_id.user_id', '=', user.id), ('status', '!=', 'draft')] + words_domain(places + ['vehicle_id.name', 'vehicle_id.license_plate'], q), order='id desc', limit=8)
            return [{'name': 'My trips', 'rows': rows(found, '/fleet/driver/trip/%d')}]
        customer = env['fleetops.customer'].sudo().search([('user_id', '=', user.id)], limit=1)
        if not customer:
            return []
        Ask, mine = env['fleetops.shipment.request'].sudo(), [('customer_id', '=', customer.id)]
        booked = Ask.search(mine + [('shipment_id', '!=', False)]).shipment_id.ids
        return [{'name': 'My bookings', 'rows': rows(Ask.search(mine + words_domain(places + ['shipment_id.name'], q), order='id desc', limit=8), '/fleet/my/requests/%d')},
                {'name': 'Shipments arranged for you', 'rows': rows(Ship.search(mine + [('id', 'not in', booked)] + words_domain(places, q), order='id desc', limit=8), '/fleet/my/shipments/%d')}]

    def _pages(self, q):
        """Pages of this person whose name fits."""
        engine, words = self._engine(), q.lower().split()
        found = {}
        if engine:
            shell = engine._shell()
            found = {i['url']: i for g in shell['menu'] for i in g['items']}
        else:
            shell = request.env.user._fleetops_frame()
        links = [l for part in shell['side'] for l in part] + list(found.values()) + [dict(l, icon=l['icon']) for l in request.env.user._fleetops_account_links()]
        rows = {}
        for link in links:
            if all(w in link['label'].lower() for w in words):
                rows.setdefault(link['url'], {'url': link['url'], 'icon': link['icon'], 'title': link['label'], 'sub': ''})
        return [{'name': 'Pages', 'rows': list(rows.values())[:5]}]

    @http.route('/fleet/search', type='http', auth='user', website=True, methods=['GET'], sitemap=False)
    def search(self, q='', inline=None, **kw):
        q = ' '.join((q or '').split())[:80]
        groups = []
        if len(q) > 1:
            engine = self._engine()
            groups = [g for g in self._pages(q) + (engine._search(q, 3 if inline else 10) if engine else self._own_trips(q)) if g['rows']]
        values = {'q': q, 'groups': groups, 'short': bool(q) and len(q) < 2}
        return request.render('fleetops.search_results' if inline else 'fleetops.search_page', values, headers=NO_STORE)
