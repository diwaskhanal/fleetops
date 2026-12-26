from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged
from odoo.tools import mute_logger

from .common import FleetopsCommon
from .test_admin import AdminCase


@tagged('post_install', '-at_install')
class TestSuggestions(FleetopsCommon):

    def setUp(self):
        super().setUp()
        self.Matcher = self.env['fleetops.matcher']
        self.start = fields.Datetime.now() + timedelta(days=50)
        self.end = self.start + timedelta(days=1)
        vals = {'company_id': self.a.company.id, 'fuel_efficiency': 10}
        self.small, self.large = self.env['fleetops.vehicle'].create([
            dict(vals, name='Small', license_plate='S', vehicle_type='van', max_weight_capacity=600),
            dict(vals, name='Large', license_plate='L', vehicle_type='truck', max_weight_capacity=9000)])
        self.second = self.env['fleetops.driver'].create({'name': 'Second', 'license_number': 'X', 'company_id': self.a.company.id})

    def _best(self, weight, **kw):
        return self.Matcher._best(self.a.company, self.start, self.end, weight, self.loc_a, **kw)

    def test_smallest_that_fits(self):
        self.assertEqual(self._best(500)[0], self.small)
        self.assertEqual(self._best(2500)[0], self.a.vehicle)
        self.assertEqual(self._best(5000)[0], self.large)
        with self.assertRaises(UserError):
            self._best(50000)
        self.assertIn('83% full', self._best(500)[2])

    def test_nearest_of_two_equal_ones(self):
        for place, (lat, lng) in ((self.loc_a, (27.7, 85.3)), (self.loc_b, (28.2, 83.9))):
            place.write({'lat': lat, 'lng': lng})
        twin = self.small.copy({'name': 'Twin', 'license_plate': 'T'})
        for vehicle, end in ((self.small, self.loc_b), (twin, self.loc_a)):
            self._make_shipment(self.a, days_from_now=20, vehicle_id=vehicle.id, driver_id=self.a.driver.id if vehicle == twin else self.second.id,
                                origin_id=self.loc_c.id, destination_id=end.id).action_confirm()
        self.assertEqual(self._best(500)[0], twin)

    def test_busy_expired_and_usual(self):
        self.small.driver_id = self.second
        self.assertEqual(self._best(500)[1], self.second, 'the usual driver')
        self.env['fleetops.document'].create({'company_id': self.a.company.id, 'driver_id': self.second.id, 'doc_type': 'license' if 'license' in dict(
            self.env['fleetops.document']._fields['doc_type'].selection) else self.env['fleetops.document']._fields['doc_type'].selection[0][0],
            'expiry_date': fields.Date.today() - timedelta(days=3)})
        self.assertEqual(self._best(500)[1], self.a.driver, 'not with a licence that has run out')
        self._make_shipment(self.a, days_from_now=50, vehicle_id=self.small.id).action_confirm()
        vehicle, driver, _why = self._best(500)
        self.assertNotEqual(vehicle, self.small)
        self.assertEqual(driver, self.second, 'the other one is on the road')
        self.assertNotIn(self.b.vehicle, [v for v, _w in self.Matcher._vehicles(self.a.vehicle | self.small, 1, self.start, self.loc_a)])

    def test_given_ones_stay(self):
        self.assertEqual(self._best(500, vehicle=self.large)[0], self.large)
        self.assertEqual(self._best(500, driver=self.second)[1], self.second)


@tagged('post_install', '-at_install')
class TestNumbers(FleetopsCommon):

    def _bill(self, litres, odometer, **extra):
        return self.env['fleetops.expense'].create(dict({
            'company_id': self.a.company.id, 'vehicle_id': self.a.vehicle.id, 'category': 'fuel', 'amount': 1000, 'litres': litres, 'odometer_km': odometer}, **extra))

    def _delivered(self, **extra):
        ship = self._make_shipment(self.a, days_from_now=extra.pop('day', 5), **extra)
        ship.action_confirm()
        ship.write({'status': 'in_transit'})
        ship.write({'status': 'delivered'})
        return ship

    def test_fuel(self):
        self.a.vehicle.odometer_km = 900
        first, second = self._bill(50, 1000), self._bill(40, 1320)
        self.assertIn('First', first.fuel_check)
        self.assertEqual((second.km_per_litre, second.fuel_odd), (8, False))
        third = self._bill(80, 1640, state='submitted')
        self.assertTrue(third.fuel_odd)
        self.assertIn('more fuel than normal', third.fuel_check)
        self.assertEqual(self.a.vehicle.odometer_km, 1320, 'only checked bills count')
        third.action_approve()
        self.assertEqual(self.a.vehicle.odometer_km, 1640)
        self._bill(40, 99999)
        self.assertEqual(self.a.vehicle.odometer_km, 1640, 'a typing mistake must not break the service plan')
        self.env['fleetops.expense'].search([('odometer_km', '=', 99999)]).write({'state': 'rejected'})
        row = self.env['fleetops.insight'].with_user(self.a.manager)._fuel(fields.Date.today() - timedelta(days=5))[0]
        self.assertEqual((row['km'], row['use'], row['litres'], row['odd'], round(row['per_km'], 3)), (640, 5.3, 170, True, 3.125))
        self.assertFalse(self.env['fleetops.insight'].with_user(self.b.manager)._fuel(fields.Date.today() - timedelta(days=5)))

    def test_delivery_type_follows_the_setting(self):
        ship = self.a.shipment
        self.assertEqual(ship.delivery_type, 'intercity')
        ship.distance_km = 12
        self.assertEqual(ship.delivery_type, 'city')
        self.env['fleetops.proof.config']._for_company(self.a.company).city_limit_km = 10
        self.env.flush_all()
        self.env.invalidate_all()
        self.assertEqual(ship.delivery_type, 'intercity')
        self.assertEqual(self.b.shipment.delivery_type, 'intercity')
        ship.distance_km = 0
        self.assertFalse(ship.delivery_type)

    def test_results(self):
        good = self._delivered()
        late = self._delivered(day=15)
        late.sudo().write({'pod_delivered_at': late.expected_delivery + timedelta(hours=2)})
        good._rate(5, 'Fast')
        late._rate(2, '')
        Insight = self.env['fleetops.insight'].with_user(self.a.manager)
        rows = Insight._drivers(fields.Datetime.now() - timedelta(days=30))
        self.assertEqual([(r['label'], r['trips'], r['on_time'], r['rating'], r['km']) for r in rows], [('Alpha Driver', 2, 50, 3.5, 160)])
        data = Insight._deliveries(fields.Datetime.now() - timedelta(days=30))
        self.assertEqual((data['routes'][0]['label'], data['types'][0]['label']), ('Place A to Place B', 'Between cities'))
        self.assertFalse(self.env['fleetops.insight'].with_user(self.b.manager)._drivers(fields.Datetime.now() - timedelta(days=30)))

    @mute_logger('odoo.addons.base.models.ir_model', 'odoo.addons.base.models.ir_rule')
    def test_crew_stays_in_the_company(self):
        person = self.env['fleetops.loader']._named(self.a.company, '  Hari   Loader ')
        self.assertEqual(person.name, 'Hari Loader')
        self.assertEqual(self.env['fleetops.loader']._named(self.a.company, 'hari loader'), person)
        self.assertNotEqual(self.env['fleetops.loader']._named(self.b.company, 'Hari Loader'), person)
        self.assertNotEqual(self.env['fleetops.loader']._named(self.a.company, 'Hari%'), person)
        with self.assertRaises(AccessError):
            person.with_user(self.b.manager).read(['name'])
        with self.assertRaises(AccessError):
            person.with_user(self.a.driver_user).write({'name': 'x'})
        with self.assertRaises(AccessError):
            person.with_user(self.a.portal).read(['name'])


@tagged('post_install', '-at_install')
class TestOnThePages(AdminCase):

    def _start(self):
        """A trip with 5 boxes that is on the road."""
        ship = self.a.shipment
        ship.action_confirm()
        stops = ship._ordered_stops()
        stops.write({'boxes': 5})
        ship.write({'status': 'in_transit'})
        return ship, stops

    def test_driver_counts_boxes_and_names_the_crew(self):
        ship, stops = self._start()
        mine = self.env['fleetops.loader'].create({'name': 'Hari', 'company_id': self.a.company.id})
        other = self.env['fleetops.loader'].create({'name': 'Stranger', 'company_id': self.b.company.id})
        self._login(self.a, 'driver')
        token = self._token('/fleet/driver/costs')
        url = '/fleet/driver/trip/%d' % ship.id
        self._post('%s/stop/%d/arrive' % (url, stops[0].id), token=token)
        page = self.url_open(url).text
        self.assertIn('Hari', page)
        self.assertNotIn('Stranger', page)
        self._post('%s/stop/%d/complete' % (url, stops[0].id), {'loader': [mine.id, other.id], 'loader_name': 'New Person', 'boxes_counted': 'x'}, token=token)
        self.assertEqual(stops[0].state, 'arrived', 'a wrong number is refused')
        self._post('%s/stop/%d/complete' % (url, stops[0].id), {'loader': [mine.id, other.id], 'loader_name': 'New Person', 'boxes_counted': '4'}, token=token)
        self.assertEqual((stops[0].state, stops[0].boxes_counted, stops[0].boxes_differ), ('done', 4, True))
        self.assertEqual(sorted(stops[0].loader_ids.mapped('name')), ['Hari', 'New Person'])
        self.assertIn('Check the boxes', ' '.join(ship.activity_ids.mapped('summary')))
        self._login(self.a, 'manager')
        page = self.url_open('/fleet/admin/shipments/%d' % ship.id).text
        for text in ('Hari, New Person', 'Count is different'):
            self.assertIn(text, page)
        self._login(self.a, 'customer')
        self.assertNotIn('New Person', self.url_open('/fleet/my/shipments/%d' % ship.id).text, 'customers do not see who loaded')

    def test_rating(self):
        ship, _stops = self._start()
        self._login(self.a, 'customer')
        token = self._token('/fleet/my/account')
        url = '/fleet/my/shipments/%d' % ship.id
        self._post(url + '/rate', {'stars': '5'}, token=token)
        self.assertFalse(ship.rating, 'not before the delivery')
        ship.write({'status': 'delivered'})
        self.assertIn('How did it go?', self.url_open(url).text)
        self._post(url + '/rate', {'stars': '9'}, token=token)
        self.assertFalse(ship.rating)
        self._post(url + '/rate', {'stars': '4', 'note': '<b>Nice</b>'}, token=token)
        self.assertEqual((ship.rating, ship.rating_note), (4, '<b>Nice</b>'))
        self.assertIn('&lt;b&gt;Nice', self.url_open(url).text)
        self._login(self.b, 'customer')
        self._post(url + '/rate', {'stars': '1'}, token=self._token('/fleet/my/account'))
        self.assertEqual(ship.rating, 4, 'only the own customer')

    def test_empty_vehicle_and_driver_are_chosen(self):
        self._login(self.a, 'manager')
        start = fields.Datetime.now() + timedelta(days=70)
        data = {'customer_id': self.a.customer.id, 'vehicle_id': '', 'driver_id': '', 'scheduled_start': start.strftime('%Y-%m-%dT%H:%M'),
                'expected_delivery': (start + timedelta(days=1)).strftime('%Y-%m-%dT%H:%M'), 'rows.stop_ids': '1'}
        for n, kind, place, km in ((1, 'pickup', self.loc_a, ''), (2, 'dropoff', self.loc_b, 9)):
            data.update({'rows.stop_ids.%d.%s' % (n, k): v for k, v in {'id': '', 'kind': kind, 'location_id': place.id, 'weight': 90, 'boxes': 3,
                                                                         'from_no': n - 1 or '', 'leg_km': km, 'note': ''}.items()})
        page = self._post('/fleet/admin/shipments/new', data)
        ship = self.env['fleetops.shipment'].search([('company_id', '=', self.a.company.id)], order='id desc', limit=1)
        self.assertEqual((ship.vehicle_id, ship.driver_id, ship.boxes, ship.delivery_type), (self.a.vehicle, self.a.driver, 3, 'city'))
        self.assertIn('Chosen for you', page.text)
        ship.action_confirm()
        page = self._post('/fleet/admin/shipments/new', data)
        self.assertEqual(page.status_code, 422, 'nothing is free any more')
        self.assertIn('is free together', page.text)
        self.assertIn(ship.name, self.url_open('/fleet/admin/shipments?kind=city').text)
        self.assertNotIn('>%s<' % ship.name, self.url_open('/fleet/admin/shipments?kind=intercity').text)

    def test_account_area(self):
        for who, own, not_mine in (('owner', '/fleet/admin', '/fleet/driver'), ('manager', '/fleet/admin', '/my/payment_method'),
                                   ('driver', '/fleet/driver', '/fleet/admin'), ('customer', '/fleet/my/account', '/fleet/admin')):
            self._login(self.a, who)
            for url in ('/my', '/my/security', '/my/account', '/my/payment_method', '/my/addresses') + (('/fleet/my/account',) if who == 'customer' else ()):
                page = self.url_open(url)
                self.assertEqual(page.status_code, 200, (who, url))
                menu = page.text.split('fo-account-side')[1].split('</aside>')[0]
                self.assertIn('href="%s"' % own, menu)
                self.assertNotIn('href="%s"' % not_mine, menu, (who, url))
                self.assertEqual(page.text.count('<h1'), 0 if url == '/my/addresses' else 1, (who, url))

    def test_help_for_everybody(self):
        for who, text in (('owner', 'Invite your team'), ('manager', 'Plan a shipment'), ('driver', 'Send a fuel bill'), ('customer', 'Follow a delivery')):
            self._login(self.a, who)
            self.assertIn(text, self.url_open('/fleet/help').text)
        self.assertNotIn('Invite your team', self.url_open('/fleet/help').text)
