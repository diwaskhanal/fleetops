import base64

from dateutil.relativedelta import relativedelta

from werkzeug.exceptions import NotFound

from odoo import fields, http
from odoo.exceptions import UserError
from odoo.http import request

from .admin_engine import Engine, has_role
from .admin_sections import SECTIONS, SETTINGS

STEP_LINKS = ('/fleet/admin/vehicles/new', '/fleet/admin/drivers/new', '/fleet/admin/customers/new', '/fleet/admin/shipments/new')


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
        pages = [('/fleet/admin/reports', 'Income and costs', 'fa-bar-chart'), ('/fleet/admin/settings', 'Settings', 'fa-cog')]
        if has_role(request.env.user, 'owner') and request.env.user.company_id._fleet_subscription():
            pages.append(('/fleet/billing', 'Subscription', 'fa-credit-card'))
        return {'top': [('/fleet/admin', 'Overview', 'fa-home'), ('/fleet/admin/map', 'Live map', 'fa-map-o')], 'end': pages}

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
            'data': data, 'money': lambda v: currency.format(v or 0), 'on_road': on_road, 'todos': self._todos(),
            'top_month': max([m['value'] for m in data['months']] + [1]), 'top_vehicle': max([b['value'] for b in data['busiest']] + [1])})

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
    def reports(self, months='6', **kw):
        denied = self._denied()
        if denied:
            return denied
        env = request.env
        count = int(months) if months in ('1', '3', '6', '12') else 6
        start = fields.Date.context_today(env.user).replace(day=1) - relativedelta(months=count - 1)
        domain = [('company_id', '=', env.company.id), ('month', '>=', start)]
        names = ('trips', 'distance_km', 'income', 'trip_costs', 'maintenance_costs', 'profit')
        Report = env['fleetops.vehicle.report']
        sums = ['%s:sum' % n for n in names]
        by_vehicle = [dict(zip(names, [v or 0 for v in row[1:]]), label=row[0].name) for row in Report._read_group(domain, ['vehicle_id'], sums)]
        by_month = [dict(zip(names, [v or 0 for v in row[1:]]), label=row[0].strftime('%B %Y'))
                    for row in Report._read_group(domain, ['month:month'], sums, order='month:month desc')]
        currency = env['fleetops.proof.config']._for_company(env.company).currency_id
        return self._render('fleetops.admin_reports', {
            'by_vehicle': sorted(by_vehicle, key=lambda r: -r['profit']), 'by_month': by_month, 'months': count,
            'total': {n: sum(r[n] for r in by_vehicle) for n in names}, 'money': currency.format})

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
