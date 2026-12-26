import base64
import re
from datetime import datetime, timedelta

from odoo.tests import HttpCase, tagged
from odoo.tools import mute_logger

from ..controllers.admin_sections import SECTIONS, SETTINGS
from ..controllers.platform import SECTIONS as PLATFORM
from .common import FleetopsCommon

PNG = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==')


class AdminCase(HttpCase, FleetopsCommon):

    def _login(self, data, who):
        user = getattr(data, 'portal' if who == 'customer' else 'driver_user' if who == 'driver' else who)
        self.authenticate(user.login, '%s-password' % user.name)

    def _token(self, url='/fleet/admin/customers/new'):
        return re.search(r'name="csrf_token" value="([^"]+)"', self.url_open(url).text).group(1)

    def _post(self, url, data=None, files=None, token=None):
        return self.url_open(url, data=dict(data or {}, csrf_token=token or self._token()), files=files)

    def _records(self, data):
        """One record of every kind for a company."""
        env, company = self.env, data.company
        vals = {'company_id': company.id}
        done = self._make_shipment(data, days_from_now=30)
        done.action_confirm()
        done.write({'status': 'in_transit'})
        done.write({'status': 'delivered'})
        data.shipment.action_confirm()
        data.shipment.write({'status': 'in_transit'})
        stop = data.shipment._ordered_stops()[0]
        stop.write({'state': 'failed_wait', 'fail_reason': 'no_access', 'fail_suggestion': 'wait', 'fail_at': datetime.now()})
        start = datetime.now().replace(microsecond=0) + timedelta(days=60)
        request = env['fleetops.shipment.request'].create(dict(vals, customer_id=data.customer.id, vehicle_type='truck', scheduled_start=start, expected_delivery=start + timedelta(days=1), stop_ids=[
            (0, 0, {'kind': 'pickup', 'location_id': self.loc_a.id, 'weight': 50, 'sequence': 10}),
            (0, 0, {'kind': 'dropoff', 'location_id': self.loc_b.id, 'weight': 50, 'sequence': 20, 'leg_km': 12, 'from_no': 1})]))
        return {
            'requests': request, 'shipments': data.shipment, 'issues': stop, 'vehicles': data.vehicle, 'drivers': data.driver, 'invoices': done,
            'maintenance': env['fleetops.maintenance'].create({'name': 'Oil', 'vehicle_id': data.vehicle.id, 'maintenance_type': 'preventive', 'description': 'Oil'}),
            'inspections': env['fleetops.inspection'].create(dict(vals, shipment_id=data.shipment.id, vehicle_id=data.vehicle.id, driver_id=data.driver.id, result='blocked', decision='pending',
                                                                  line_ids=[(0, 0, {'item_name': 'Brakes', 'critical': True, 'ok': False})])),
            'documents': env['fleetops.document'].create(dict(vals, doc_type='insurance', vehicle_id=data.vehicle.id, expiry_date=start)),
            'payments': env['fleetops.payment'].create({'shipment_id': done.id, 'amount': 5, 'method': 'cash'}),
            'costs': env['fleetops.expense'].create(dict(vals, vehicle_id=data.vehicle.id, category='fuel', amount=10, state='submitted')),
            'customers': data.customer, 'customer-invites': env['fleetops.customer.invite'].create(dict(vals, name='Guest')),
            'team': data.manager, 'team-invites': env['fleetops.team.invitation'].create(dict(vals, email='new_%d@example.com' % company.id)),
            'places': env['fleetops.location'].create(dict(vals, name='Yard', lat=27.7, lng=85.3)),
            'crew': env['fleetops.loader'].create(dict(vals, name='Hari Loader', phone='9811111111')),
            'checklist': env['fleetops.checklist.item'].create(dict(vals, name='Horn')),
            'tasks': env['fleetops.task'].create(dict(vals, name='Open a depot')),
            'roles': env['fleetops.role'].create(dict(vals, name='Accountant', can_money=True)),
            'news': env['fleetops.news'].create(dict(vals, name='Closed on Friday', body='Hello {name}', audience='customers')),
            'sms': env['fleetops.sms'].create(dict(vals, phone='+9779800000000', body='Hello')),
        }


@tagged('post_install', '-at_install')
class TestAdminScreens(AdminCase):

    def _open_everything(self, who):
        records = self._records(self.a)
        self.assertEqual(set(records), set(SECTIONS), 'every screen needs a test record')
        self._login(self.a, who)
        for key, section in SECTIONS.items():
            allowed = who == 'owner' or section.role != 'owner'
            tabs = [''] + ['?tab=' + t[0] for t in section.tabs] + ['?q=a%25_%27', '?page=x', '?page=99', '?csv=1']
            urls = ['/fleet/admin/%s%s' % (key, t) for t in tabs] + ['/fleet/admin/%s/%d' % (key, records[key].id)]
            for url in urls:
                self.assertEqual(self.url_open(url).status_code, 200 if allowed else 404, url)
            if allowed and section.form and key not in ('shipments', 'requests', 'invoices', 'issues', 'inspections', 'payments', 'costs', 'team-invites', 'customer-invites', 'sms'):
                self.assertIn('foa-save', self.url_open(urls[-1]).text, 'a page with fields needs a Save button: ' + key)
            can_create = allowed and section.create
            page = self.url_open('/fleet/admin/%s/new' % key)
            self.assertEqual((page.status_code, 'foa-save' in page.text), (200, True) if can_create else (404, False), key)
        for page, section in SETTINGS.items():
            allowed = who == 'owner' or section.role != 'owner'
            answer = self.url_open('/fleet/admin/settings/' + page)
            self.assertEqual((answer.status_code, 'foa-save' in answer.text), (200, True) if allowed else (404, False), page)
        for url in ('/fleet/admin', '/fleet/admin/map', '/fleet/admin/map/data', '/fleet/admin/reports?months=12', '/fleet/admin/reports?view=deliveries', '/fleet/admin/reports?view=drivers', '/fleet/admin/reports?view=fuel', '/fleet/admin/help', '/fleet/admin/settings',
                    '/fleet/admin/requests/%d/map' % records['requests'].id, '/fleet/admin/shipments/%d/map' % records['shipments'].id):
            self.assertEqual(self.url_open(url).status_code, 200, url)
        for url in ('/fleet/admin/nonsense', '/fleet/admin/vehicles/999999', '/fleet/platform', '/fleet/platform/companies'):
            self.assertEqual(self.url_open(url).status_code, 404, url)

    def test_styles_and_scripts_compile(self):
        for bundle in ('web.assets_frontend', 'web.assets_backend'):
            files = self.env['ir.qweb']._get_asset_bundle(bundle, css=True, js=True)
            css = files.css().raw.decode()
            self.assertFalse(files.css_errors, bundle)
            self.assertNotIn('css error', css.lower())
        self.assertIn('.foa-shell', self.env['ir.qweb']._get_asset_bundle('web.assets_frontend', css=True, js=False).css().raw.decode())

    def test_owner_opens_every_screen(self):
        self._open_everything('owner')

    def test_manager_opens_every_screen(self):
        self._open_everything('manager')


@tagged('post_install', '-at_install')
class TestAdminSafety(AdminCase):

    def test_other_companies_stay_closed(self):
        theirs = self._records(self.b)
        self._login(self.a, 'owner')
        token = self._token()
        for key, section in SECTIONS.items():
            rec = theirs[key]
            url = '/fleet/admin/%s/%d' % (key, rec.id)
            self.assertEqual(self.url_open(url).status_code, 404, url)
            self.assertEqual(self._post(url, {'name': 'Taken over'}, token=token).status_code, 404, url)
            for action in [a.key for a in section.actions] + ['delete', 'note']:
                self.assertEqual(self._post('%s/do/%s' % (url, action), {'text': 'x', 'reason': 'x'}, token=token).status_code, 404, action)
            self.assertTrue(rec.exists(), key)
        for url in ('requests/%d/map' % theirs['requests'].id, 'shipments/%d/map' % theirs['shipments'].id):
            self.assertEqual(self.url_open('/fleet/admin/' + url).status_code, 404)
        self.assertEqual(self.b.vehicle.name, 'Beta Truck')
        for page in ('vehicles', 'customers', 'shipments', 'drivers', 'team', 'vehicles?q=Beta', 'shipments?csv=1'):
            self.assertNotIn('Beta ', self.url_open('/fleet/admin/' + page).text)

    @mute_logger('odoo.http')
    def test_who_may_come_in(self):
        self.authenticate(None, None)
        for url in ('/fleet/admin', '/fleet/admin/vehicles', '/fleet/admin/settings/prices', '/fleet/platform', '/fleet/platform/plans'):
            self.assertIn('/web/login', self.url_open(url).url)
        self._login(self.a, 'customer')
        for url in ('/fleet/admin', '/fleet/admin/vehicles', '/fleet/admin/vehicles/%d' % self.a.vehicle.id, '/fleet/admin/map/data', '/fleet/platform'):
            self.assertEqual(self.url_open(url).status_code, 404, url)
        self._login(self.a, 'driver')
        for url in ('/fleet/admin', '/fleet/admin/vehicles', '/fleet/admin/settings/prices', '/fleet/admin/reports'):
            self.assertIn('/fleet/driver', self.url_open(url).url)
        self._login(self.a, 'manager')
        self.assertEqual(self.url_open('/fleet/admin/vehicles/%d' % self.a.vehicle.id, data={'name': 'No token'}).status_code, 400)
        self.assertEqual(self.a.vehicle.name, 'Alpha Truck')

    def test_choices_from_another_company_are_refused(self):
        self._login(self.a, 'manager')
        url = '/fleet/admin/vehicles/%d' % self.a.vehicle.id
        page = self._post(url, {'name': 'Mine', 'driver_id': self.b.driver.id})
        self.assertEqual(page.status_code, 422)
        self.assertIn('from the list', page.text)
        self.assertEqual((self.a.vehicle.name, self.a.vehicle.driver_id), ('Alpha Truck', self.env['fleetops.driver']))

    def test_fields_that_are_not_on_the_page_are_ignored(self):
        self._login(self.a, 'manager')
        self._post('/fleet/admin/vehicles/%d' % self.a.vehicle.id, {'name': 'Renamed', 'company_id': self.b.company.id, 'last_lat': '5'})
        self.assertEqual((self.a.vehicle.name, self.a.vehicle.company_id, self.a.vehicle.last_lat), ('Renamed', self.a.company, 0))
        self._post('/fleet/admin/customers/%d' % self.a.customer.id, {'name': 'Kept', 'user_id': self.a.manager.id})
        self.assertEqual(self.a.customer.user_id, self.a.portal)

    def test_team(self):
        self._login(self.a, 'owner')
        token = self._token()
        url = '/fleet/admin/team/%d' % self.a.manager.id
        self._post(url, {'fleetops_role': 'driver', 'active': '1', 'login': 'changed@example.com'}, token=token)
        self.assertEqual((self.a.manager.fleetops_role, self.a.manager.login), ('driver', 'alpha_manager@example.com'))
        self._post(url, {'fleetops_role': 'driver'}, token=token)
        self.assertFalse(self.a.manager.active)
        page = self._post('/fleet/admin/team/%d' % self.a.owner.id, {'fleetops_role': 'driver', 'active': '1'}, token=token)
        self.assertIn('at least one active owner', page.text)
        self.assertEqual(self.a.owner.fleetops_role, 'owner')
        self.assertIn('/fleet/admin/tasks', page.text, 'still an owner on the same page')
        self.assertEqual(self.url_open('/fleet/admin/tasks').status_code, 200, 'and afterwards')

    def test_secrets_never_come_back(self):
        self._login(self.a, 'owner')
        self._post('/fleet/admin/settings/distances', {'google_distances': '1', 'google_key': 'secret-google-key', 'google_daily_limit': '7'})
        self._post('/fleet/admin/settings/messages', {'sms_enabled': '1', 'sms_mode': 'twilio', 'twilio_token': 'secret-twilio'})
        config = self.env['fleetops.proof.config']._for_company(self.a.company)
        self.assertEqual((config.google_key, config.google_daily_limit, config.twilio_token), ('secret-google-key', 7, 'secret-twilio'))
        for page in ('distances', 'messages'):
            self.assertNotIn('secret-', self.url_open('/fleet/admin/settings/' + page).text)
        self._post('/fleet/admin/settings/distances', {'google_distances': '1', 'google_key': '', 'google_daily_limit': '7'})
        self.assertEqual(config.google_key, 'secret-google-key', 'an empty field keeps the key')
        self.assertFalse(self.env['fleetops.proof.config']._for_company(self.b.company).google_key)

    def test_uploads(self):
        self._login(self.a, 'manager')
        url = '/fleet/admin/documents/new'
        data = {'doc_type': 'insurance', 'vehicle_id': self.a.vehicle.id}
        page = self._post(url, data, files={'file': ('photo.png', b'<svg onload=alert(1)>', 'image/png')})
        self.assertIn('Only photos', page.text)
        self._post(url, data, files={'file': ('paper.exe', PNG, 'image/png')})
        doc = self.env['fleetops.document'].search([('vehicle_id', '=', self.a.vehicle.id)])
        self.assertEqual((len(doc), doc.filename), (1, 'paper.png'))
        self.assertEqual(self.url_open('/web/content/fleetops.document/%d/file' % doc.id).content, PNG)
        self._login(self.b, 'owner')
        self.assertEqual(self.url_open('/web/content/fleetops.document/%d/file' % doc.id).status_code, 404)

    def test_text_is_shown_as_text(self):
        self.a.customer.name = '<script>alert(1)</script>'
        self.a.driver.name = '=1+1'
        self._login(self.a, 'manager')
        for url in ('customers', 'customers/%d' % self.a.customer.id, 'shipments', 'shipments/%d' % self.a.shipment.id):
            self.assertNotIn('<script>alert(1)', self.url_open('/fleet/admin/' + url).text)
        self.assertIn("'=1+1", self.url_open('/fleet/admin/drivers?csv=1').text)


@tagged('post_install', '-at_install')
class TestAdminWork(AdminCase):
    """A normal day on the website: everything a manager needs, without opening Odoo."""

    def _route(self, *stops):
        data = {'rows.stop_ids': '1', 'rows.stop_ids.9999.kind': '', 'rows.stop_ids.9999.id': ''}
        for number, (kind, place, weight, source, km) in enumerate(stops, 1):
            data.update({'rows.stop_ids.%d.%s' % (number, k): v for k, v in {
                'id': '', 'kind': kind, 'location_id': place.id, 'weight': weight, 'from_no': source, 'leg_km': km, 'boxes': '', 'note': ''}.items()})
        return data

    def _trip(self, days=40, **extra):
        start = datetime.now() + timedelta(days=days)
        return dict({'customer_id': self.a.customer.id, 'vehicle_id': self.a.vehicle.id, 'driver_id': self.a.driver.id,
                     'scheduled_start': start.strftime('%Y-%m-%dT%H:%M'), 'expected_delivery': (start + timedelta(days=1)).strftime('%Y-%m-%dT%H:%M')}, **extra)

    def test_shipment_from_start_to_paid(self):
        self._login(self.a, 'manager')
        token = self._token()
        route = self._route(('pickup', self.loc_a, 100, '', ''), ('dropoff', self.loc_b, 100, 1, 25))
        page = self._post('/fleet/admin/shipments/new', self._trip(**route), token=token)
        ship = self.env['fleetops.shipment'].search([('company_id', '=', self.a.company.id)], order='id desc', limit=1)
        self.assertTrue(page.url.endswith('/fleet/admin/shipments/%d' % ship.id), page.text[:3000] if page.status_code != 200 else page.url)
        self.assertEqual((ship.weight, ship.distance_km, ship.status, ship.stop_ids.mapped('kind')), (100, 25, 'draft', ['pickup', 'dropoff']))
        url = '/fleet/admin/shipments/%d' % ship.id
        # a longer route, in another order
        route = self._route(('pickup', self.loc_a, 60, '', ''), ('pickup', self.loc_c, 40, '', 5), ('dropoff', self.loc_b, 40, 2, 10), ('dropoff', self.loc_a, 60, 1, 7))
        self._post(url, self._trip(**route), token=token)
        stops = ship._ordered_stops()
        self.assertEqual((len(stops), ship.distance_km, ship.weight), (4, 22, 100))
        self.assertEqual((stops[2].pickup_id, stops[3].pickup_id), (stops[1], stops[0]))
        before = stops.ids
        self._post(url, self._trip(**route), token=token)
        self.assertEqual(ship._ordered_stops().ids, before, 'saving without a change leaves the stops alone')
        page = self._post(url, self._trip(**self._route(('pickup', self.loc_a, 60, '', ''), ('dropoff', self.loc_b, 10, 1, 3))), token=token)
        self.assertEqual(page.status_code, 422, 'weights must add up')
        self.assertEqual(len(ship.stop_ids), 4)
        for action, status in (('confirm', 'confirmed'), ('start', 'in_transit'), ('delivered', 'delivered')):
            self._post('%s/do/%s' % (url, action), token=token)
            self.assertEqual(ship.status, status)
        page = self._post(url + '/do/delivered', token=token)
        self.assertIn('no longer possible', page.text)
        self._post(url + '/do/pay', {'amount': '100.50', 'method': 'cash', 'date': '2026-12-01', 'reference': 'R1'}, token=token)
        self.assertEqual((ship.amount_paid, ship.payment_state, ship.payment_ids.recorded_by), (100.5, 'partial', self.a.manager))
        page = self._post(url + '/do/pay', {'amount': '5', 'method': 'online', 'date': '2026-12-01'}, token=token)
        self.assertEqual(ship.amount_paid, 100.5, 'an online payment cannot be typed in')
        self._post('/fleet/admin/payments/%d/do/void' % ship.payment_ids.id, {'reason': 'x'}, token=token)
        self.assertEqual(ship.payment_ids.state, 'recorded', 'only the owner cancels payments')
        self._post(url + '/do/note', {'text': 'Called <b>them</b>'}, token=token)
        self.assertIn('Called &lt;b&gt;them', self.url_open(url).text)

    def test_distances_are_filled_in(self):
        self.loc_a.write({'lat': 27.7172, 'lng': 85.3240})
        self.loc_b.write({'lat': 28.2096, 'lng': 83.9856})
        self._login(self.a, 'manager')
        self._post('/fleet/admin/shipments/new', self._trip(**self._route(('pickup', self.loc_a, 10, '', ''), ('dropoff', self.loc_b, 10, 1, ''))))
        ship = self.env['fleetops.shipment'].search([('company_id', '=', self.a.company.id)], order='id desc', limit=1)
        self.assertGreater(ship.distance_km, 140)
        self.assertEqual(ship.route_source, 'estimate')

    def test_times_follow_the_users_clock(self):
        self.a.manager.tz = 'Asia/Kathmandu'
        self._login(self.a, 'manager')
        data = self._trip(**self._route(('pickup', self.loc_a, 10, '', ''), ('dropoff', self.loc_b, 10, 1, 5)))
        data.update(scheduled_start='2027-02-01T10:00', expected_delivery='2027-02-02T10:00')
        self._post('/fleet/admin/shipments/new', data)
        ship = self.env['fleetops.shipment'].search([('company_id', '=', self.a.company.id)], order='id desc', limit=1)
        self.assertEqual(str(ship.scheduled_start), '2027-02-01 04:15:00')
        self.assertIn('2027-02-01T10:00', self.url_open('/fleet/admin/shipments/%d' % ship.id).text)

    def test_requests(self):
        records = self._records(self.a)
        request = records['requests']
        self._login(self.a, 'manager')
        token = self._token()
        url = '/fleet/admin/requests/%d' % request.id
        page = self._post(url + '/do/approve', {'vehicle': self.b.vehicle.id, 'driver': self.b.driver.id}, token=token)
        self.assertIn('from the list', page.text)
        self.assertEqual(request.status, 'submitted')
        page = self._post(url + '/do/approve', {'vehicle': self.a.vehicle.id, 'driver': self.a.driver.id}, token=token)
        self.assertEqual((request.status, request.shipment_id.vehicle_id), ('approved', self.a.vehicle))
        self.assertTrue(page.url.endswith('/fleet/admin/shipments/%d' % request.shipment_id.id))
        page = self._post('/fleet/admin/shipments/%d/do/cancel' % request.shipment_id.id, {'reason': 'other', 'note': ''}, token=token)
        self.assertIn('describe the reason', page.text)
        self._post('/fleet/admin/shipments/%d/do/cancel' % request.shipment_id.id, {'reason': 'duplicate'}, token=token)
        self.assertEqual(request.status, 'cancelled')
        # a problem on the road, a blocked vehicle, a cost
        self._post('/fleet/admin/issues/%d/do/wait' % records['issues'].id, {'note': 'Call the shop'}, token=token)
        self.assertEqual((records['issues'].state, records['issues'].decision_note), ('arrived', 'Call the shop'))
        page = self._post('/fleet/admin/inspections/%d/do/override' % records['inspections'].id, {'reason': ''}, token=token)
        self.assertEqual(records['inspections'].decision, 'pending')
        self._post('/fleet/admin/inspections/%d/do/override' % records['inspections'].id, {'reason': 'Repaired'}, token=token)
        self.assertEqual((records['inspections'].decision, records['inspections'].decided_by), ('overridden', self.a.manager))
        self._post('/fleet/admin/costs/%d/do/approve' % records['costs'].id, token=token)
        self.assertEqual(records['costs'].state, 'approved')
        page = self._post('/fleet/admin/costs/%d' % records['costs'].id, {'amount': '1'}, token=token)
        self.assertEqual(records['costs'].amount, 10, 'an approved cost is locked')

    def test_add_change_and_remove(self):
        self._login(self.a, 'owner')
        token = self._token()
        self._post('/fleet/admin/vehicles/new', {
            'name': 'Van 9', 'license_plate': 'V-9', 'vehicle_type': 'van', 'daily_rate': '1,500', 'status': 'available', 'rows.part_ids': '1',
            'rows.part_ids.1.id': '', 'rows.part_ids.1.name': 'Tyres', 'rows.part_ids.1.interval_km': '20000'}, token=token)
        van = self.env['fleetops.vehicle'].search([('name', '=', 'Van 9')])
        self.assertEqual((van.company_id, van.daily_rate, van.part_ids.mapped('name')), (self.a.company, 1500, ['Tyres']))
        page = self._post('/fleet/admin/vehicles/new', {'name': 'No plate', 'license_plate': ' ', 'vehicle_type': 'van'}, token=token)
        self.assertEqual(page.status_code, 422)
        self.assertIn('No plate', page.text, 'what was typed is kept')
        self._post('/fleet/admin/vehicles/%d' % van.id, {'rows.part_ids': '1'}, token=token)
        self.assertFalse(van.part_ids)
        self._post('/fleet/admin/vehicles/%d/do/delete' % van.id, token=token)
        self.assertFalse(van.exists())
        self.assertEqual(self._post('/fleet/admin/vehicles/%d/do/delete' % self.a.vehicle.id, token=token).status_code, 404, 'it has shipments')
        page = self._post('/fleet/admin/customers/new', {'name': 'Walk-in', 'phone': '1'}, token=token)
        walk_in = self.env['fleetops.customer'].search([('name', '=', 'Walk-in')])
        page = self._post('/fleet/admin/customers/%d/do/invite' % walk_in.id, token=token)
        self.assertIn('/fleet/customer/join/', page.text)
        page = self._post('/fleet/admin/team-import', files={'file': ('t.csv', b'name,email,role\nRam,ram@example.com,driver\n', 'text/csv')}, token=token)
        self.assertIn('/fleet/team/join/', page.text)
        rates = self.env['fleetops.proof.config']._for_company(self.a.company).rate_ids
        data = {'fuel_price': '180', 'rows.rate_ids': '1'}
        for number, rate in enumerate(rates, 1):
            data.update({'rows.rate_ids.%d.%s' % (number, k): v for k, v in {
                'id': rate.id, 'vehicle_type': rate.vehicle_type, 'daily_rate': 777, 'hourly_rate': rate.hourly_rate, 'fuel_efficiency': rate.fuel_efficiency}.items()})
        self._post('/fleet/admin/settings/prices', data, token=token)
        self.assertEqual(set(rates.mapped('daily_rate')), {777})

    def test_paused_company_cannot_add(self):
        sub = self.env['fleetops.subscription']._start_trial(self.a.company, self.env.ref('fleetops.plan_business'))
        sub.state = 'suspended'
        self._login(self.a, 'manager')
        page = self._post('/fleet/admin/shipments/new', self._trip(**self._route(('pickup', self.loc_a, 10, '', ''), ('dropoff', self.loc_b, 10, 1, 5))))
        self.assertIn('is paused', page.text)


@tagged('post_install', '-at_install')
class TestPlatformPages(AdminCase):

    def test_platform_team(self):
        plan = self.env.ref('fleetops.plan_business')
        sub = self.env['fleetops.subscription']._start_trial(self.a.company, plan)
        user = self._make_user(self.env.ref('base.main_company'), 'platform', ['base.group_user', 'fleetops.group_fleetops_platform'])
        self.authenticate(user.login, 'platform-password')
        for key in PLATFORM:
            for url in (key, key + '?csv=1', key + '?q=a'):
                self.assertEqual(self.url_open('/fleet/platform/' + url).status_code, 200, url)
        for url in ('/fleet/platform', '/fleet/platform/settings', '/fleet/platform/companies/%d' % sub.id, '/fleet/platform/plans/%d' % plan.id, '/fleet/platform/plans/new'):
            self.assertEqual(self.url_open(url).status_code, 200, url)
        self.assertIn('/fleet/platform', self.url_open('/fleet/admin/vehicles').url, 'no way into the data of a company')
        token = self._token('/fleet/platform/settings')
        page = self._post('/fleet/platform/companies/%d/do/invoice' % sub.id, token=token)
        invoice = sub._open_invoice()
        self.assertTrue(page.url.endswith('/fleet/platform/invoices/%d' % invoice.id))
        self._post('/fleet/platform/invoices/%d/do/paid' % invoice.id, {'note': 'Bank 77'}, token=token)
        self.assertEqual((invoice.state, invoice.payment_note, sub.state), ('paid', 'Bank 77', 'active'))
        self._post('/fleet/platform/plans/new', {'name': 'Tiny', 'currency_id': plan.currency_id.id, 'monthly_price': '99', 'public': '1', 'active': '1'}, token=token)
        self.assertEqual(self.env['fleetops.plan'].search([('name', '=', 'Tiny')]).monthly_price, 99)
        self._post('/fleet/platform/settings', {'confirm': '1'}, token=token)
        self.authenticate(None, None)
        self.assertEqual(self.url_open('/fleet/signup').status_code, 404, 'sign-up is switched off')

    def test_owner_cannot_use_platform_pages(self):
        sub = self.env['fleetops.subscription']._start_trial(self.a.company, self.env.ref('fleetops.plan_business'))
        invoice = sub._new_invoice(sub.plan_id)
        self._login(self.a, 'owner')
        self.assertEqual(self._post('/fleet/platform/invoices/%d/do/paid' % invoice.id, {'note': 'x'}).status_code, 404)
        self.assertEqual(self._post('/fleet/platform/settings', {'signup': '1'}).status_code, 404)
        self.assertEqual(invoice.state, 'open')
