import base64

from dateutil.relativedelta import relativedelta

from werkzeug.exceptions import NotFound

from odoo import fields, http
from odoo.exceptions import UserError
from odoo.http import request
from odoo.tools import format_date

from .admin_engine import Engine, has_role
from .admin_sections import SECTIONS, SETTINGS
from .help import OFFICE, OWNER

STEP_LINKS = ('/fleet/admin/vehicles/new', '/fleet/admin/drivers/new', '/fleet/admin/customers/new', '/fleet/admin/shipments/new')

REPORTS = [('money', 'Money'), ('deliveries', 'Deliveries'), ('drivers', 'Drivers'), ('fuel', 'Fuel')]


def number(value):
    return '{:,.0f}'.format(value or 0)


def percent(value):
    return '–' if value is None else '%d%%' % value


def stars(row):
    return '%.1f of 5' % row['rating'] if row['rating'] else '–'


class FleetopsAdmin(Engine, http.Controller):
    """The company's own admin pages, for owners and managers."""
    area = '/fleet/admin'
    sections = SECTIONS

    def _denied(self):
        user = request.env.user
        if has_role(user, 'manager'):
            return None
        if has_role(user, 'platform'):
            return request.redirect('/fleet/platform')
        if user.has_group('fleetops.group_fleetops_driver'):
            return request.redirect('/fleet/driver')
        raise NotFound()

    def _pages(self):
        pages = [('/fleet/admin/settings', 'Settings', 'fa-cog')]
        if has_role(request.env.user, 'owner') and request.env.user.company_id._fleet_subscription():
            pages.append(('/fleet/billing', 'Subscription', 'fa-credit-card'))
        pages.append(('/fleet/admin/help', 'Help', 'fa-question-circle-o'))
        return {'top': [('/fleet/admin', 'Overview', 'fa-home'), ('/fleet/admin/map', 'Live map', 'fa-map-o'),
                        ('/fleet/admin/reports', 'Reports', 'fa-bar-chart')], 'end': pages}

    # ---------------- overview ----------------
    @http.route('/fleet/admin', type='http', auth='user', website=True, methods=['GET'], sitemap=False)
    def overview(self, **kw):
        denied = self._denied()
        if denied:
            return denied
        env = request.env
        data = env['fleetops.dashboard'].get_data()
        currency = env['res.currency'].browse(data['currency_id'])
        for step, link in zip(data['steps'], STEP_LINKS):
            step['url'] = link
        on_road = env['fleetops.shipment'].search([('company_id', '=', env.company.id), ('status', '=', 'in_transit')],
                                                  order='expected_delivery', limit=8)
        return self._render('fleetops.admin_overview', {
            'attention': self._attention(), 'data': data, 'money': lambda v: currency.format(v or 0), 'on_road': on_road, 'todos': self._todos(),
            'top_month': max([m['value'] for m in data['months']] + [1]), 'top_vehicle': max([b['value'] for b in data['busiest']] + [1])})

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
        denied = self._denied()
        if denied:
            return denied
        todo = request.env['mail.activity'].search([('id', '=', todo_id), ('user_id', '=', request.env.uid)])
        if todo:
            _result, error = self._guard(todo.action_done)
            self._tell(error or 'Done.', 'danger' if error else 'success')
        return request.redirect('/fleet/admin')

    # ---------------- live map ----------------
    @http.route('/fleet/admin/map', type='http', auth='user', website=True, methods=['GET'], sitemap=False)
    def live_map(self, **kw):
        denied = self._denied()
        if denied:
            return denied
        company = request.env.company
        return self._render('fleetops.admin_map', {
            'mode': request.env['fleetops.proof.config']._for_company(company).tracking_mode, 'allowed': company._fleet_has_feature('tracking')})

    @http.route('/fleet/admin/map/data', type='http', auth='user', website=True, methods=['GET'], sitemap=False)
    def live_map_data(self, **kw):
        if self._denied():
            raise NotFound()
        return request.make_json_response(request.env['fleetops.vehicle'].get_live_map(), headers=[('Cache-Control', 'no-store')])

    @http.route('/fleet/admin/<any(requests,shipments):key>/<int:rec_id>/map', type='http', auth='user', website=True, methods=['GET'], sitemap=False)
    def trip_map(self, key, rec_id, **kw):
        rec = not self._denied() and self._find(SECTIONS[key], rec_id)
        if not rec:
            raise NotFound()
        return request.make_json_response(rec.get_map_data(), headers=[('Cache-Control', 'no-store')])

    # ---------------- income and costs ----------------
    @http.route('/fleet/admin/reports', type='http', auth='user', website=True, methods=['GET'], sitemap=False)
    def reports(self, months='6', view='money', **kw):
        denied = self._denied()
        if denied:
            return denied
        env = request.env
        count = int(months) if months in ('1', '3', '6', '12') else 6
        view = view if view in dict(REPORTS) else 'money'
        start = fields.Date.context_today(env.user).replace(day=1) - relativedelta(months=count - 1)
        currency = env['fleetops.proof.config']._for_company(env.company).currency_id
        page = getattr(self, '_report_' + view)(start, lambda v: currency.format(v or 0))
        return self._render('fleetops.admin_report_page', dict(page, views=REPORTS, view=view, months=count))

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
        data = request.env['fleetops.insight']._deliveries(start)
        every = data['all']

        def rows(part):
            return [{'cells': [r['label'], r['trips'], number(r['km']), number(r['boxes']), percent(r['on_time']), money(r['income'])]} for r in data[part]]
        columns = ['Trips', 'Km', 'Boxes', 'On time', 'Income']
        return {
            'intro': 'What was delivered, where to, and for whom.',
            'tiles': [('Delivered', every['trips'], '%s km' % number(every['km'])), ('On time', percent(every['on_time']), 'up to 30 minutes late counts'),
                      ('Boxes', number(every['boxes']), ''), ('Problems at a stop', every['problems'], ''),
                      ('Customer rating', stars(every), '%d rating(s)' % every['ratings'])],
            'parts': [{'title': 'City or long distance', 'columns': ['Type'] + columns, 'rows': rows('types')},
                      {'title': 'Busiest routes', 'columns': ['Route'] + columns, 'rows': rows('routes')},
                      {'title': 'Customers', 'columns': ['Customer'] + columns, 'rows': rows('customers')},
                      {'title': 'Loading crew', 'columns': ['Person', 'Pickups', 'Boxes'], 'note': 'When several people load together, the boxes count for each of them.',
                       'rows': [{'cells': [r['label'], r['pickups'], number(r['boxes'])]} for r in data['crew']], 'empty': 'Nobody was ticked at a pickup in this period.'}]}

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

    @http.route('/fleet/admin/help', type='http', auth='user', website=True, methods=['GET'], sitemap=False)
    def help(self, **kw):
        return self._denied() or self._render('fleetops.admin_help', {'topics': OFFICE + (OWNER if has_role(request.env.user, 'owner') else [])})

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
        extra = {'setting_pages': [(s.key.split('/')[1], s.label) for s in SETTINGS.values() if has_role(user, s.role)]}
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
        return self._denied() or self._serve_list(key, query)

    @http.route('/fleet/admin/<string:key>/new', type='http', auth='user', website=True, methods=['GET', 'POST'], csrf=True, sitemap=False)
    def section_new(self, key, **post):
        return self._denied() or self._serve_new(key, post)

    @http.route('/fleet/admin/<string:key>/<int:rec_id>', type='http', auth='user', website=True, methods=['GET', 'POST'], csrf=True, sitemap=False)
    def section_record(self, key, rec_id, **post):
        return self._denied() or self._serve_record(key, rec_id, post)

    @http.route('/fleet/admin/<string:key>/<int:rec_id>/do/<string:action>', type='http', auth='user', website=True, methods=['POST'], csrf=True)
    def section_do(self, key, rec_id, action, **post):
        return self._denied() or self._serve_do(key, rec_id, action, post)
