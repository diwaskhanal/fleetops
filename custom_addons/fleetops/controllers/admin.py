import base64
from dateutil.relativedelta import relativedelta

from werkzeug.exceptions import NotFound

from odoo import fields, http
from odoo.exceptions import UserError
from odoo.http import request
from odoo.tools import format_date

from .admin_engine import Engine, can, has_role, hello, parse, picture, show
from .admin_sections import SECTIONS, SETTINGS
from .help import MARKETING, OFFICE, OWNER
from ..models.role import SWITCHES

STEP_LINKS = ('/fleet/admin/vehicles/new', '/fleet/admin/drivers/new', '/fleet/admin/customers/new', '/fleet/admin/shipments/new')

REPORTS = [('money', 'Money'), ('deliveries', 'Deliveries'), ('ratings', 'Ratings'), ('drivers', 'Drivers'), ('fuel', 'Fuel')]
MARKETING_REPORTS = [r for r in REPORTS if r[0] in ('deliveries', 'ratings')]
# What waits for an answer: section, the state that waits, the button that is used most, the picture
DECISIONS = [('requests', [('status', '=', 'submitted')], 'approve'), ('issues', [('state', '=', 'failed_wait')], None),
             ('inspections', [('result', '=', 'blocked'), ('decision', '=', 'pending')], 'reassign'), ('costs', [('state', '=', 'submitted')], 'approve')]
DRIVER_IDEAS = {'wait': 'wait', 'retry_later': 'retry', 'skip': 'skip', 'return': 'return'}


def number(value):
    return '{:,.0f}'.format(value or 0)


def percent(value):
    return '–' if value is None else '%d%%' % value


def stars(row):
    return '%.1f of 5' % row['rating'] if row['rating'] else '–'


def receipt_of(cost):
    """Address of the receipt, and of a small picture of it when it is a photo."""
    if not cost.with_context(bin_size=True).receipt:
        return {}
    photo = not (cost.receipt_filename or '').lower().endswith('.pdf')
    return {'file': '/web/%s/fleetops.expense/%d/receipt' % ('image' if photo else 'content', cost.id),
            'thumb': '/web/image/fleetops.expense/%d/receipt/300x300' % cost.id if photo else ''}


class FleetopsAdmin(Engine, http.Controller):
    """The company's own admin pages, for owners and managers."""
    area = '/fleet/admin'
    sections = SECTIONS

    def _denied(self, marketing=False, needs=()):
        """Closed for marketing and for own roles, unless a page says that it is meant for them too.
        `needs` is what has to be switched on for an own role; True leaves that check to the page."""
        user = request.env.user
        if has_role(user, 'manager'):
            return None
        if has_role(user, 'marketing'):
            if marketing:
                return None
            raise NotFound()
        if has_role(user, 'custom'):
            if needs is True or any(can(user, s) for s in needs):
                return None
            raise NotFound()
        if has_role(user, 'platform'):
            return request.redirect('/fleet/platform')
        if user.has_group('fleetops.group_fleetops_driver'):
            return request.redirect('/fleet/driver')
        raise NotFound()

    def _to_decide(self):
        """The questions this person can answer."""
        return [d for d in DECISIONS if self._for_me(SECTIONS[d[0]]) and self._may_act(SECTIONS[d[0]])] if not has_role(request.env.user, 'marketing') else []

    def _pages(self):
        user = request.env.user
        if has_role(user, 'custom'):
            return {'top': [('/fleet/admin', 'Overview', 'fa-home')] + ([('/fleet/admin/approvals', 'Approvals', 'fa-check-circle-o')] if self._to_decide() else [])
                    + ([('/fleet/admin/map', 'Live map', 'fa-map-o')] if can(user, 'live') else []),
                    'end': ([('/fleet/admin/reports', 'Reports', 'fa-bar-chart')] if can(user, 'reports') else []) + [('/fleet/admin/help', 'Help', 'fa-question-circle-o')]}
        if not has_role(request.env.user, 'manager'):
            return {'top': [('/fleet/admin', 'Overview', 'fa-home')],
                    'end': [('/fleet/admin/keep', 'Keep in touch', 'fa-heart-o'), ('/fleet/admin/reviews', 'Reviews', 'fa-star-o'), ('/fleet/admin/reports', 'Reports', 'fa-bar-chart'), ('/fleet/admin/help', 'Help', 'fa-question-circle-o')]}
        return {'top': [('/fleet/admin', 'Overview', 'fa-home'), ('/fleet/admin/approvals', 'Approvals', 'fa-check-circle-o'), ('/fleet/admin/map', 'Live map', 'fa-map-o')],
                'end': [('/fleet/admin/reports', 'Reports', 'fa-bar-chart'), ('/fleet/admin/help', 'Help', 'fa-question-circle-o')]}

    def _more_items(self, menu):
        user, item = request.env.user, lambda url, label, icon: {'key': url.split('/')[-1], 'label': label, 'url': url, 'icon': icon, 'count': 0}   # noqa: E731
        talk = next((g for g in menu if g['title'] == 'Messages'), None)
        if not talk:
            talk = {'title': 'Messages', 'items': []}
            menu.insert(0, talk)
        talk['items'].insert(0, item('/fleet/chat', 'Messages', 'fa-comments-o'))
        talk.update(url='/fleet/chat', icon='fa-comments-o', unread=sum(request.env['fleetops.chat'].sudo()._unread(user).values()))
        if has_role(user, 'marketing') or (has_role(user, 'custom') and not can(user, 'customers')):
            return
        next(g for g in menu if g['title'] == 'Customers')['items'][1:1] = [
            item('/fleet/admin/keep', 'Keep in touch', 'fa-heart-o'), item('/fleet/admin/reviews', 'Reviews', 'fa-star-o')]
        if has_role(user, 'custom'):
            return
        group = next(g for g in menu if g['title'] == 'Settings')
        pages = [{'key': s.key, 'label': s.label, 'url': '/fleet/admin/' + s.key, 'icon': 'fa-cog', 'count': 0} for s in SETTINGS.values() if has_role(user, s.role)]
        if has_role(user, 'owner') and user.company_id._fleet_subscription():
            pages.append({'key': 'billing', 'label': 'Subscription', 'url': '/fleet/billing', 'icon': 'fa-credit-card', 'count': 0})
        group.update(items=pages + group['items'], url='/fleet/admin/settings/prices', icon='fa-cog')

    def _waiting_rows(self):
        """The oldest questions with a name, because that says more than a number."""
        rows = []
        for key, waiting, _main in self._to_decide():
            section = SECTIONS[key]
            for rec in self._model(section).search(section.domain(request.env) + waiting, order='id', limit=3 - len(rows)) if len(rows) < 3 else ():
                row = getattr(self, '_decision_' + key)(rec)
                rows.append({'url': self._address(section, rec), 'icon': section.icon, 'text': row['title'], 'note': ' · '.join(filter(None, [row['kind'], row['who']]))})
        return rows

    def _answers_for(self, section, records):
        return [self._decision(section, rec) for rec in records]

    # ---------------- overview ----------------
    @http.route('/fleet/admin', type='http', auth='user', website=True, methods=['GET'], sitemap=False)
    def overview(self, **kw):
        denied = self._denied(marketing=True, needs=True)
        if denied:
            return denied
        env = request.env
        if has_role(env.user, 'custom'):
            return self._own_role_overview()
        if not has_role(env.user, 'manager'):
            return self._marketing_overview()
        data = env['fleetops.dashboard'].get_data()
        currency = env['res.currency'].browse(data['currency_id'])
        for step, link in zip(data['steps'], STEP_LINKS):
            step['url'] = link
        on_road = env['fleetops.shipment'].search([('company_id', '=', env.company.id), ('status', '=', 'in_transit')],
                                                  order='expected_delivery', limit=8)
        return self._render('fleetops.admin_overview', {
            'hello': hello(), 'decisions': self._decisions(4), 'attention': self._attention(), 'data': data, 'money': lambda v: currency.format(v or 0), 'on_road': on_road, 'todos': self._todos(),
            'top_month': max([m['value'] for m in data['months']] + [1]), 'top_vehicle': max([b['value'] for b in data['busiest']] + [1])})

    # ---------------- approvals ----------------
    def _decisions(self, limit=30):
        """Everything that waits for an answer, with the answer that fits most often first."""
        rows = []
        for key, waiting, main in self._to_decide():
            section = SECTIONS[key]
            rows += [self._decision(section, rec) for rec in self._model(section).search(section.domain(request.env) + waiting, order='id', limit=limit)]
        return rows[:limit]

    def _decision(self, section, rec):
        key, main = section.key, next(d[2] for d in DECISIONS if d[0] == section.key)
        row = getattr(self, '_decision_' + key)(rec)
        acts = {a['key']: a for a in self._actions(section, rec) if a['key'] not in ('distances', 'repair')}
        first = acts.pop(main or DRIVER_IDEAS.get(rec.fail_suggestion, 'wait'), None)
        if key == 'requests' and first:
            row['free'] = all(a['value'] for a in first['ask'])
            row['picked'] = [(dict(a['options']).get(a['value']) or '').split(' (')[0] for a in first['ask'] if a['value']]
        return dict(row, key=key, id=rec.id, first=first, others=list(acts.values()), address=self._address(section, rec), icon=section.icon)

    def _decision_requests(self, rec):
        facts = [show(rec, 'scheduled_start'), '%s kg' % show(rec, 'weight'), '%s km' % show(rec, 'distance_km')]
        return {'kind': 'Booking', 'pic': picture(rec, rec.vehicle_type), 'title': '%s to %s' % (rec.origin_id.name, rec.destination_id.name), 'who': rec.customer_id.name,
                'facts': facts + (['%d boxes' % rec.boxes] if rec.boxes else []) + (['Asks for %s' % rec.wished_driver_id.sudo().name] if rec.wished_driver_id else []), 'amount': show(rec, 'estimated_cost'), 'note': rec.notes, 'yes': 'Approve'}

    def _decision_costs(self, rec):
        facts = [show(rec, 'date'), rec.vehicle_id.name] + (['%s litres' % show(rec, 'litres')] if rec.litres else [])
        return {'kind': 'Cost', 'checks': rec._checks(), 'pic': picture(rec.vehicle_id), 'title': show(rec, 'category'), 'who': rec.driver_id.name or rec.create_uid.name, 'facts': facts, 'amount': show(rec, 'amount'),
                'note': rec.note, 'yes': 'Approve', **receipt_of(rec)}

    def _decision_issues(self, rec):
        ideas = {'wait': 'Wait there', 'retry_later': 'Come back later', 'skip': 'Skip this stop', 'return': 'Return the cargo'}
        return {'kind': 'Delivery problem', 'pic': picture(rec.shipment_id.vehicle_id), 'title': '%s: %s' % (rec.location_id.name, show(rec, 'fail_reason')), 'who': rec.shipment_id.driver_id.name,
                'facts': [rec.shipment_id.name, show(rec, 'fail_at')], 'note': rec.fail_note, 'urgent': True, 'yes': ideas.get(rec.fail_suggestion, 'Wait there'),
                'says': 'The driver suggests this. Another answer is under More.' if rec.fail_suggestion else ''}

    def _decision_inspections(self, rec):
        return {'kind': 'Vehicle check', 'pic': picture(rec.vehicle_id), 'title': '%s cannot leave' % rec.vehicle_id.name, 'who': rec.driver_id.name, 'facts': [rec.shipment_id.name, show(rec, 'date')],
                'note': rec.issue_summary, 'urgent': True, 'yes': 'Take out of service'}

    @http.route('/fleet/admin/approvals', type='http', auth='user', website=True, methods=['GET'], sitemap=False)
    def approvals(self, **kw):
        return self._denied(needs=[SECTIONS[d[0]].change for d in DECISIONS]) or self._render('fleetops.admin_approvals', {'decisions': self._decisions()})

    # ---------------- roles made by the owner ----------------
    def _own_role_overview(self):
        """A start page with what is switched on, and what waits for this person."""
        shell = self._shell()
        role = request.env.user.sudo().fleetops_role_id
        notes = {s[0]: s[3] for s in SWITCHES}
        pages = [dict(p, note='') for part in shell['side'] for p in part if p['url'] not in ('/fleet/admin', '/fleet/admin/approvals')]
        for page in pages:
            section = SECTIONS.get(page['url'].split('/')[-1])
            page['note'] = notes.get(section.needs[0], '') if section and section.needs else {
                '/fleet/chat': 'Write to your colleagues.', '/fleet/admin/map': notes['live'], '/fleet/admin/reports': notes['reports'], '/fleet/admin/help': 'Short answers.'}.get(page['url'], '')
        return self._render('fleetops.admin_own_role', {'hello': hello(), 'role': role, 'pages': pages, 'decisions': self._decisions(4), 'todos': self._todos()})

    # ---------------- marketing ----------------
    def _marketing_overview(self):
        """Read by the system, because this role has no access to shipments. Only totals leave this method, and no amounts."""
        env = request.env
        start = fields.Date.context_today(env.user) - relativedelta(months=3)
        Insight = env['fleetops.insight'].sudo()
        trips = Insight._trips(start)
        own = [('company_id', '=', env.company.id)]
        first = fields.Date.context_today(env.user).replace(day=1)
        months = {first - relativedelta(months=n): 0 for n in range(5, -1, -1)}
        for trip in Insight._trips(min(months)):
            months[trip.pod_delivered_at.date().replace(day=1)] += 1
        return self._render('fleetops.admin_marketing', {
            'months': [{'name': m.strftime('%b'), 'trips': n} for m, n in months.items()], 'top_month': max([*months.values(), 1]),
            'routes': Insight._deliveries(start)['routes'][:5], 'quiet': env['fleetops.customer'].search(own)._news_groups()['quiet'][::-1],
            'hello': hello(), 'every': env['fleetops.insight'].sudo()._summary(trips), 'ratings': self._ratings(trips, 5), 'stars': stars, 'percent': percent,
            'customers': env['fleetops.customer'].search_count(own), 'online': env['fleetops.customer'].search_count(own + [('user_id', '!=', False)])})

    def _ratings(self, trips, limit=100):
        rated = trips.filtered('rating').sorted(lambda t: t.rated_at or t.write_date, reverse=True)[:limit]
        return [{'date': show(t, 'rated_at'), 'customer': t.customer_id.name or '', 'route': '%s to %s' % (t.origin_id.name, t.destination_id.name),
                 'stars': t.rating, 'note': t.rating_note or ''} for t in rated]

    @http.route('/fleet/admin/reviews', type='http', auth='user', website=True, methods=['GET'], sitemap=False)
    def reviews(self, stars='', **kw):
        denied = self._denied(marketing=True, needs=('customers',))
        if denied:
            return denied
        rated = request.env['fleetops.insight'].sudo()._trips(fields.Date.context_today(request.env.user) - relativedelta(months=12)).filtered('rating')
        chosen = int(stars) if stars in ('1', '2', '3', '4', '5') else 0
        counts = [(n, len(rated.filtered(lambda t, n=n: t.rating == n))) for n in (5, 4, 3, 2, 1)]
        return self._render('fleetops.admin_reviews', {
            'average': sum(rated.mapped('rating')) / len(rated) if rated else 0, 'counts': counts, 'most': max([c[1] for c in counts] + [1]), 'stars': chosen,
            'ratings': self._ratings(rated.filtered(lambda t: not chosen or t.rating == chosen), 60)})

    @http.route('/fleet/admin/keep', type='http', auth='user', website=True, methods=['GET'], sitemap=False)
    def keep_in_touch(self, **kw):
        denied = self._denied(marketing=True, needs=('customers',))
        if denied:
            return denied
        found = request.env['fleetops.customer'].search([('company_id', '=', request.env.company.id)])._news_groups()

        def rows(key, words):
            return [{'rec': c, 'pic': picture(c), 'when': words % format_date(request.env, when.date(), date_format='d MMM yyyy') if when else ''} for c, when in found[key]]
        return self._render('fleetops.admin_keep', {'groups': [
            {'name': 'Quiet for 60 days or more', 'rows': rows('quiet', 'Last order %s'), 'write': 'customers_quiet', 'none': 'Nobody. Good.'},
            {'name': 'Never ordered', 'rows': rows('new', '%s'), 'write': 'customers_new', 'none': 'Everybody has ordered at least once.'},
            {'name': 'Order regularly', 'rows': rows('active', 'Last order %s')[::-1], 'write': '', 'none': 'Nobody yet.'}]})

    def _attention(self):
        """Vehicles somebody should look at, with the reason."""
        env, today = request.env, fields.Date.context_today(request.env.user)
        own = [('company_id', '=', env.company.id)]
        rows = [{'url': '/fleet/admin/vehicles/%d' % r['id'], 'name': r['label'], 'text': 'Uses more fuel than normal', 'style': 'red'}
                for r in env['fleetops.insight']._fuel(today - relativedelta(months=3)) if r['odd']]
        for job in env['fleetops.maintenance'].search(own + [('status', 'in', ('planned', 'in_progress')), ('start_date', '<=', today + relativedelta(days=14))],
                                                      order='start_date', limit=6):
            rows.append({'url': '/fleet/admin/maintenance/%d' % job.id, 'name': job.vehicle_id.name, 'style': 'amber',
                         'text': 'In the workshop' if job.status == 'in_progress' else 'Service %s' % format_date(env, job.start_date)})
        return rows

    def _todos(self):
        """The person's own reminders that belong to a page here."""
        links = {s.model: s.key for s in SECTIONS.values() if not s.opens}
        rows = []
        activities = request.env['mail.activity'].search([('user_id', '=', request.env.uid)], order='date_deadline', limit=30)
        for act in activities.filtered(lambda a: a.res_model in links):
            rows.append({'id': act.id, 'text': act.summary or act.activity_type_id.name, 'date': act.date_deadline,
                         'url': '/fleet/admin/%s/%d' % (links[act.res_model], act.res_id), 'late': act.date_deadline < fields.Date.context_today(act)})
        return rows[:10]

    @http.route('/fleet/admin/todo/<int:todo_id>/done', type='http', auth='user', website=True, methods=['POST'], csrf=True)
    def todo_done(self, todo_id, **post):
        denied = self._denied(needs=True)
        if denied:
            return denied
        todo = request.env['mail.activity'].search([('id', '=', todo_id), ('user_id', '=', request.env.uid)])
        if todo:
            _result, error = self._guard(todo.action_done)
            self._tell(error or 'Done.', 'danger' if error else 'success')
        return request.redirect('/fleet/admin')

    # ---------------- who is free ----------------
    @http.route('/fleet/admin/shipments/free', type='http', auth='user', website=True, methods=['GET'], sitemap=False)
    def free_then(self, start='', end='', trip='', booking='', kind='', **kw):
        """Vehicles and drivers with the reason why they cannot be chosen, for the times on the form."""
        if self._denied(needs=('trips_edit',)):
            raise NotFound()
        env = request.env
        Shipment = env['fleetops.shipment']
        try:
            begin, until = (parse(env, Shipment._fields[n], v) for n, v in (('scheduled_start', start), ('expected_delivery', end)))
        except UserError:
            begin = until = None
        if not begin or not until or until <= begin:
            return request.make_json_response({'known': False})
        own = [('company_id', '=', env.company.id)]
        if booking:
            Booking = env['fleetops.shipment.request']
            if kind not in dict(Booking._fields['vehicle_type'].selection):
                return request.make_json_response({'known': False})
            mine = Booking.browse(int(booking) if booking.isdigit() else [])
            others = env['fleetops.vehicle'].search(own + [('vehicle_type', '!=', kind)])
            free = Booking._get_available_drivers(kind, begin, until, env.company)
            return request.make_json_response({'known': True, 'busy': {
                'preferred_vehicle_id': {**{v.id: 'another type' for v in others}, **mine._taken_vehicles(kind, begin, until, env.company)},
                'wished_driver_id': {d.id: 'not free' for d in env['fleetops.driver'].search(own) if d not in free}}})
        busy = {'vehicle_id': {}, 'driver_id': {}}
        clashes = Shipment.with_context(skip_shipment_id=int(trip) if trip.isdigit() else 0)
        for ship in clashes.search(own + clashes._busy_domain(begin, until), order='scheduled_start'):
            for name, found in busy.items():
                found.setdefault(ship[name].id, 'on the road with %s' % ship.name if ship.status == 'in_transit' else 'booked for %s' % ship.name)
        Booking = env['fleetops.shipment.request'].with_context(skip_shipment_id=clashes.env.context['skip_shipment_id'])
        free = env['fleetops.vehicle']
        for kind, _label in free._fields['vehicle_type'].selection:
            free |= Booking._get_available_vehicles(kind, begin, until, env.company)
        for vehicle in env['fleetops.vehicle'].search(own):
            if vehicle.id not in busy['vehicle_id'] and (vehicle not in free or vehicle.status == 'maintenance'):
                busy['vehicle_id'][vehicle.id] = 'in the workshop'
        return request.make_json_response({'known': True, 'busy': busy}, headers=[('Cache-Control', 'no-store')])

    # ---------------- live map ----------------
    @http.route('/fleet/admin/map', type='http', auth='user', website=True, methods=['GET'], sitemap=False)
    def live_map(self, **kw):
        denied = self._denied(needs=('live',))
        if denied:
            return denied
        company = request.env.company
        return self._render('fleetops.admin_map', {
            'mode': request.env['fleetops.proof.config']._for_company(company).tracking_mode, 'allowed': company._fleet_has_feature('tracking')})

    def _live_data(self):
        """With only the map switched on, the system reads the own company's vehicles and leaves out the way to the shipment."""
        user, Vehicle = request.env.user, request.env['fleetops.vehicle']
        if not has_role(user, 'custom') or can(user, 'trips'):
            return Vehicle.get_live_map()
        data = Vehicle.sudo().get_live_map()
        for v in data['vehicles']:
            v.update(trip_id=False, trip='', customer='')
        return data

    @http.route('/fleet/admin/map/data', type='http', auth='user', website=True, methods=['GET'], sitemap=False)
    def live_map_data(self, **kw):
        if self._denied(needs=('live',)):
            raise NotFound()
        return request.make_json_response(self._live_data(), headers=[('Cache-Control', 'no-store')])

    @http.route('/fleet/admin/<any(requests,shipments):key>/<int:rec_id>/map', type='http', auth='user', website=True, methods=['GET'], sitemap=False)
    def trip_map(self, key, rec_id, **kw):
        rec = not self._denied(needs=('trips',)) and self._find(SECTIONS[key], rec_id)
        if not rec:
            raise NotFound()
        return request.make_json_response(rec.get_map_data(), headers=[('Cache-Control', 'no-store')])

    # ---------------- income and costs ----------------
    @http.route('/fleet/admin/reports', type='http', auth='user', website=True, methods=['GET'], sitemap=False)
    def reports(self, months='6', view='money', **kw):
        denied = self._denied(marketing=True, needs=('reports',))
        if denied:
            return denied
        env = request.env
        views = REPORTS if has_role(env.user, 'manager') else MARKETING_REPORTS
        count = int(months) if months in ('1', '3', '6', '12') else 6
        view = view if view in dict(views) else views[0][0]
        start = fields.Date.context_today(env.user).replace(day=1) - relativedelta(months=count - 1)
        currency = env['fleetops.proof.config'].sudo()._for_company(env.company).currency_id
        page = getattr(self, '_report_' + view)(start, lambda v: currency.format(v or 0))
        return self._render('fleetops.admin_report_page', dict(page, views=views, view=view, months=count))

    def _report_money(self, start, money):
        names = ('trips', 'distance_km', 'income', 'trip_costs', 'maintenance_costs', 'profit')
        Report, sums = request.env['fleetops.vehicle.report'], ['%s:sum' % n for n in names]
        domain = [('company_id', '=', request.env.company.id), ('month', '>=', start)]
        vehicles = sorted(Report._read_group(domain, ['vehicle_id'], sums), key=lambda r: -(r[6] or 0))
        months = Report._read_group(domain, ['month:month'], sums, order='month:month desc')
        total = [sum(r[i] or 0 for r in vehicles) for i in range(1, 7)]

        def line(label, row, url=None):
            return {'url': url, 'cells': [label, row[1] or 0, number(row[2])] + [money(v) for v in row[3:7]]}
        columns = ['Trips', 'Km', 'Income', 'Fuel and trips', 'Maintenance', 'Left over']
        return {
            'intro': 'Delivered trips before tax, minus approved costs and maintenance.',
            'tiles': [('Income', money(total[2]), ''), ('Costs', money(total[3] + total[4]), ''), ('Left over', money(total[5]), ''),
                      ('Trips', total[0], '%s km' % number(total[1]))],
            'parts': [{'title': 'Per vehicle', 'columns': ['Vehicle'] + columns, 'rows': [line(r[0].name, r, '/fleet/admin/vehicles/%d' % r[0].id) for r in vehicles]},
                      {'title': 'Per month', 'columns': ['Month'] + columns, 'rows': [line(r[0].strftime('%B %Y'), r) for r in months]}]}

    def _report_deliveries(self, start, money):
        office = has_role(request.env.user, 'manager')   # marketing gets the same totals, without amounts and names of staff
        data = request.env['fleetops.insight'].sudo(not office)._deliveries(start)
        every = data['all']

        def rows(part):
            return [{'cells': [r['label'], r['trips'], number(r['km']), number(r['boxes']), percent(r['on_time'])] + ([money(r['income'])] if office else [])} for r in data[part]]
        columns = ['Trips', 'Km', 'Boxes', 'On time'] + (['Income'] if office else [])
        return {
            'intro': 'What was delivered, where to, and for whom.',
            'tiles': [('Delivered', every['trips'], '%s km' % number(every['km'])), ('On time', percent(every['on_time']), 'up to 30 minutes late counts'),
                      ('Boxes', number(every['boxes']), ''), ('Problems at a stop', every['problems'], ''),
                      ('Customer rating', stars(every), '%d rating(s)' % every['ratings'])],
            'parts': [{'title': 'City or long distance', 'columns': ['Type'] + columns, 'rows': rows('types')},
                      {'title': 'Busiest routes', 'columns': ['Route'] + columns, 'rows': rows('routes')},
                      {'title': 'Customers', 'columns': ['Customer'] + columns, 'rows': rows('customers')}] + ([
                      {'title': 'Loading crew', 'columns': ['Person', 'Pickups', 'Boxes'], 'note': 'When several people load together, the boxes count for each of them.',
                       'rows': [{'cells': [r['label'], r['pickups'], number(r['boxes'])]} for r in data['crew']], 'empty': 'Nobody was ticked at a pickup in this period.'}] if office else [])}

    def _report_ratings(self, start, money):
        trips = request.env['fleetops.insight'].sudo()._trips(start)
        every, rows = request.env['fleetops.insight'].sudo()._summary(trips), self._ratings(trips)
        return {
            'intro': 'What customers said after their delivery.',
            'tiles': [('Average', stars(every), '%d rating(s)' % every['ratings']), ('Five stars', sum(1 for t in trips if t.rating == 5), ''),
                      ('Two stars or less', sum(1 for t in trips if 0 < t.rating <= 2), 'worth a call')],
            'parts': [{'title': 'Newest first', 'columns': ['Date', 'Customer', 'Route', 'Stars', 'Words'], 'empty': 'No ratings in this period.',
                       'rows': [{'cells': [r['date'], r['customer'], r['route'], '★' * r['stars'], r['note'] or '–']} for r in rows]}]}

    def _report_drivers(self, start, money):
        rows = request.env['fleetops.insight']._drivers(start)
        return {
            'intro': 'Results of delivered trips. Late trips are not always the fault of the driver, so ask before you judge.',
            'tiles': [],
            'parts': [{'title': 'Drivers', 'columns': ['Driver', 'Trips', 'Km', 'Boxes', 'On time', 'Problems', 'Rating'], 'rows': [
                {'url': '/fleet/admin/drivers/%d' % r['id'], 'cells': [r['label'], r['trips'], number(r['km']), number(r['boxes']), percent(r['on_time']), r['problems'], stars(r)]}
                for r in rows]}]}

    def _report_fuel(self, start, money):
        rows = request.env['fleetops.insight']._fuel(start)
        litres, amount = sum(r['litres'] for r in rows), sum(r['amount'] for r in rows)
        return {
            'intro': 'Approved fuel bills. Km per litre needs at least two bills with litres and odometer.',
            'tiles': [('Fuel costs', money(amount), ''), ('Litres', number(litres), ''), ('To look at', sum(1 for r in rows if r['odd']), 'vehicle(s) using more than normal')],
            'parts': [{'title': 'Per vehicle', 'columns': ['Vehicle', 'Bills', 'Litres', 'Cost', 'Cost per km', 'Km per litre', 'Expected', 'Result'], 'rows': [
                {'url': '/fleet/admin/vehicles/%d' % r['id'], 'badge': 'red' if r['odd'] else 'green' if r['use'] else 'grey',
                 'cells': [r['label'], r['fills'], number(r['litres']), money(r['amount']), money(r['per_km']) if r['per_km'] else '–', r['use'] or '–',
                           '%.10g' % r['normal'] if r['normal'] else '–', 'More than normal' if r['odd'] else 'Normal' if r['use'] else 'Not enough data']} for r in rows]}]}

    def _own_topics(self):
        """Help about the pages that are switched on."""
        mine = {p['url'] for part in self._shell()['side'] for p in part} | {i['url'] for g in self._shell()['menu'] for i in g['items']}
        return [t for t in OFFICE if t[2] in mine]

    @http.route('/fleet/admin/help', type='http', auth='user', website=True, methods=['GET'], sitemap=False)
    def help(self, **kw):
        user = request.env.user
        topics = OFFICE + (OWNER if has_role(user, 'owner') else []) if has_role(user, 'manager') else self._own_topics() if has_role(user, 'custom') else MARKETING
        return self._denied(marketing=True, needs=True) or self._render('fleetops.admin_help', {'topics': topics})

    # ---------------- settings ----------------
    def _setting(self, page):
        section = SETTINGS.get(page)
        if self._denied() or not section or not has_role(request.env.user, section.role):
            return None, None
        config = request.env['fleetops.proof.config']._for_company(request.env.company)
        return section, request.env['fleetops.proof.config'].browse(config.id)   # with the rights of the user again

    @http.route('/fleet/admin/settings', type='http', auth='user', website=True, methods=['GET'], sitemap=False)
    def settings_home(self, **kw):
        return self._denied() or request.redirect('/fleet/admin/settings/prices')

    @http.route('/fleet/admin/settings/<string:page>', type='http', auth='user', website=True, methods=['GET', 'POST'], csrf=True, sitemap=False)
    def settings(self, page, **post):
        section, config = self._setting(page)
        if not section:
            return self._denied() or self._gone()
        return self._save(section, config, post) if request.httprequest.method == 'POST' else self._form(section, config)

    @http.route('/fleet/admin/settings/<string:page>/do/<string:action>', type='http', auth='user', website=True, methods=['POST'], csrf=True)
    def settings_do(self, page, action, **post):
        section, config = self._setting(page)
        if not section:
            return self._denied() or self._gone()
        return self._do(section, config, action, post)

    def _form_extra(self, section):
        if not section.single:
            return {}
        user = request.env.user
        extra = {}
        if section.key == 'settings/payments' and has_role(user, 'owner'):
            Provider = request.env['payment.provider'].sudo()
            extra['providers'] = [
                {'code': code, 'name': name,
                 'state': Provider.search([('code', '=', code), ('company_id', '=', request.env.company.id)], limit=1).state or 'disabled'}
                for code, name in request.env['fleetops.payment.setup']._providers()]
        return extra

    # ---------------- the owner's payment account ----------------
    @http.route('/fleet/admin/provider/<string:code>', type='http', auth='user', website=True, methods=['GET', 'POST'], csrf=True, sitemap=False)
    def provider(self, code, **post):
        denied = self._denied()
        if denied:
            return denied
        Setup = request.env['fleetops.payment.setup']
        names = dict(Setup._providers())
        if not has_role(request.env.user, 'owner') or code not in names:
            raise NotFound()
        config = request.env['fleetops.proof.config']._for_company(request.env.company)
        draft = Setup.new({'company_id': request.env.company.id, 'code': code, 'when': config.online_payment if config.online_payment != 'off' else 'delivered'})
        draft._onchange_code()
        error = None
        if request.httprequest.method == 'POST':
            def work():
                known = {line.field_name: line for line in draft.line_ids}
                setup = Setup.create({
                    'code': code, 'mode': post.get('mode') if post.get('mode') in ('test', 'enabled', 'disabled') else 'test',
                    'when': post.get('when') if post.get('when') in ('delivered', 'confirmed') else 'delivered',
                    'line_ids': [(0, 0, {'field_name': n, 'label': known[n].label, 'value': (post.get('key_' + n) or '').strip()}) for n in known]})
                return setup.action_save()
            _result, error = self._guard(work)
            if not error:
                self._tell('Payment account saved.')
                return request.redirect('/fleet/admin/settings/payments')
        return self._render('fleetops.admin_provider', {
            'name': names[code], 'code': code, 'lines': draft.line_ids, 'error': error,
            'mode': post.get('mode') or draft.mode, 'when': post.get('when') or draft.when})

    # ---------------- many invitations at once ----------------
    @http.route('/fleet/admin/team-import', type='http', auth='user', website=True, methods=['GET', 'POST'], csrf=True, sitemap=False)
    def team_import(self, **post):
        denied = self._denied()
        if denied:
            return denied
        if not has_role(request.env.user, 'owner'):
            raise NotFound()
        lines = error = None
        upload = request.httprequest.files.get('file')
        if request.httprequest.method == 'POST':
            def work():
                data = upload.read(200001) if upload else b''
                if not data or len(data) > 200000:
                    raise UserError("Choose a CSV file of at most 200 KB.")
                wizard = request.env['fleetops.team.bulk.invite'].create({'csv_file': base64.b64encode(data), 'csv_filename': 'team.csv'})
                wizard.action_import()
                return wizard.line_ids
            lines, error = self._guard(work)
        return self._render('fleetops.admin_team_import', {'lines': lines, 'error': error})

    # ---------------- all other screens ----------------
    @http.route('/fleet/admin/<string:key>', type='http', auth='user', website=True, methods=['GET'], sitemap=False)
    def section_list(self, key, **query):
        return self._denied(marketing=True, needs=True) or self._serve_list(key, query)

    @http.route('/fleet/admin/<string:key>/new', type='http', auth='user', website=True, methods=['GET', 'POST'], csrf=True, sitemap=False)
    def section_new(self, key, **post):
        return self._denied(marketing=True, needs=True) or self._serve_new(key, post)

    @http.route('/fleet/admin/<string:key>/<int:rec_id>', type='http', auth='user', website=True, methods=['GET', 'POST'], csrf=True, sitemap=False)
    def section_record(self, key, rec_id, **post):
        return self._denied(marketing=True, needs=True) or self._serve_record(key, rec_id, post)

    @http.route('/fleet/admin/<string:key>/<int:rec_id>/do/<string:action>', type='http', auth='user', website=True, methods=['POST'], csrf=True)
    def section_do(self, key, rec_id, action, **post):
        return self._denied(marketing=True, needs=True) or self._serve_do(key, rec_id, action, post)
