import json
import re
from datetime import datetime, timedelta

from odoo.exceptions import ValidationError
from odoo.tests import HttpCase, tagged
from odoo.tools import mute_logger

from .common import FleetopsCommon


@tagged('post_install', '-at_install')
class TestPages(HttpCase, FleetopsCommon):

    def _token(self, url):
        page = self.url_open(url)
        return re.search(r'name="csrf_token" value="([^"]+)"', page.text).group(1)

    def _login(self, data, who):
        user = getattr(data, 'portal' if who == 'customer' else 'driver_user' if who == 'driver' else who)
        self.authenticate(user.login, '%s-password' % user.name)

    # ---------------- companies ----------------
    def _sign_up(self, **changes):
        self.authenticate(None, None)
        data = {'company_name': 'Gamma Freight', 'owner_name': 'Gita', 'email': 'gita@example.com', 'password': 'long-enough',
                'password_confirm': 'long-enough', 'terms': '1', 'plan': self.env.ref('fleetops.plan_business').id}
        data.update(changes)
        data['csrf_token'] = self._token('/fleet/signup')
        return self.url_open('/fleet/signup/submit', data={k: v for k, v in data.items() if v is not None})

    def test_company_sign_up(self):
        self.assertIn('Business', self.url_open('/fleet/pricing').text)
        self._sign_up()
        user = self.env['res.users'].search([('login', '=', 'gita@example.com')])
        self.assertTrue(user.has_group('base.group_user') and user.has_group('fleetops.group_fleetops_owner'))
        self.assertFalse(user.has_group('base.group_system') or user.has_group('fleetops.group_fleetops_platform'))
        self.assertEqual((user.company_id.name, user.company_ids), ('Gamma Freight', user.company_id))
        self.assertTrue(user.fleetops_terms_accepted_at)
        sub = user.company_id._fleet_subscription()
        self.assertEqual((sub.state, sub.plan_id.name), ('trial', 'Business'))
        self.authenticate('gita@example.com', 'long-enough')
        self.assertEqual(self.url_open('/fleet/billing').status_code, 200)

    def test_sign_up_checks(self):
        for changes, text in (({'password': 'short', 'password_confirm': 'short'}, 'at least 8'), ({'password_confirm': 'different'}, 'do not match'),
                              ({'terms': None}, 'accept the terms'), ({'email': 'nonsense'}, 'check the email'), ({'company_name': 'Alpha'}, 'already registered'),
                              ({'email': 'ALPHA_owner@example.com'}, 'already exists')):
            self.assertIn(text, self._sign_up(**changes).text, changes)
        self.assertFalse(self.env['res.company'].search([('name', '=', 'Gamma Freight')]))

    def test_sign_up_is_slowed_down(self):
        codes = [self._sign_up(password='x').status_code for _i in range(11)]
        self.assertEqual((codes[0], codes[-1]), (200, 429))

    # ---------------- customers ----------------
    def _booking(self, **changes):
        fmt = '%Y-%m-%dT%H:%M'
        start = datetime.now() + timedelta(days=20)
        stops = [{'kind': 'pickup', 'location_id': self.loc_a.id, 'weight': 100, 'boxes': 2, 'leg_km': '', 'note': '', 'from_no': ''},
                 {'kind': 'dropoff', 'location_id': self.loc_b.id, 'weight': 100, 'boxes': 2, 'leg_km': 1, 'note': '<b>gate</b>', 'from_no': 1}]
        data = {'scheduled_start': start.strftime(fmt), 'expected_delivery': (start + timedelta(days=2)).strftime(fmt), 'vehicle_type': 'truck',
                'stops_json': json.dumps(stops), 'origin_id': self.loc_a.id, 'destination_id': self.loc_b.id, 'weight': 100, 'distance_km': 1,
                'notes': '<script>alert(1)</script>', 'csrf_token': self._token('/fleet/my/requests/new')}
        data.update(changes)
        return data

    def test_booking_uses_our_distance_not_the_browsers(self):
        self.loc_a.write({'lat': 27.7172, 'lng': 85.3240})
        self.loc_b.write({'lat': 28.2096, 'lng': 83.9856})
        self._login(self.a, 'customer')
        data = self._booking()
        page = self.url_open('/fleet/my/requests/quote', data=data)
        self.assertIn('Review your booking', page.text)
        self.assertNotIn('<script>alert(1)', page.text)
        self.url_open('/fleet/my/requests/confirm', data=data)
        req = self.env['fleetops.shipment.request'].search([('customer_id', '=', self.a.customer.id)])
        self.assertEqual(len(req), 1)
        self.assertGreater(req.distance_km, 150)
        self.assertEqual((req.company_id, req.route_source), (self.a.company, 'estimate'))
        detail = self.url_open('/fleet/my/requests/%d' % req.id)
        self.assertEqual(detail.status_code, 200)
        self.assertIn('data-fo-map', detail.text)
        self.assertEqual(len(self.url_open('/fleet/my/requests/%d/map' % req.id).json()['stops']), 2)

    def test_free_vehicles(self):
        self._login(self.a, 'customer')
        fmt = '%Y-%m-%dT%H:%M'

        def free(day):
            start = datetime.now() + timedelta(days=day)
            return self.url_open('/fleet/my/availability?vehicle_type=truck&scheduled_start=%s&expected_delivery=%s' % (
                start.strftime(fmt), (start + timedelta(days=1)).strftime(fmt))).json()['vehicles']
        self.a.shipment.action_confirm()   # days 10 to 12
        self.assertEqual([v['name'] for v in free(20)], ['Alpha Truck'])
        self.assertEqual(free(11), [])

    def test_a_booked_vehicle_cannot_be_chosen(self):
        truck = self.a.vehicle
        first = self._first_booking(truck)
        self._login(self.a, 'customer')
        data = self._booking(preferred_vehicle_id=truck.id)
        times = 'vehicle_type=truck&scheduled_start=%s&expected_delivery=%s' % (data['scheduled_start'], data['expected_delivery'])
        answer = self.url_open('/fleet/my/availability?' + times).json()
        self.assertEqual((answer['vehicles'], answer['taken']), ([], [{'name': truck.name, 'why': 'already booked'}]), 'it waits for its answer, but the truck is asked for')
        self.assertNotIn('Review your booking', self.url_open('/fleet/my/requests/quote', data=data).text)
        self.url_open('/fleet/my/requests/confirm', data=data)
        self.assertEqual(self.env['fleetops.shipment.request'].search([('customer_id', '=', self.a.customer.id)]), first, 'nothing was saved')
        with self.assertRaises(ValidationError):
            first.copy({'preferred_vehicle_id': truck.id})
        first.action_reject()
        self.assertEqual([v['id'] for v in self.url_open('/fleet/my/availability?' + times).json()['vehicles']], [truck.id])

    def _first_booking(self, truck):
        start = datetime.now() + timedelta(days=20)
        return self.env['fleetops.shipment.request'].create({
            'customer_id': self.a.customer.id, 'company_id': self.a.company.id, 'vehicle_type': 'truck', 'origin_id': self.loc_a.id, 'destination_id': self.loc_b.id,
            'weight': 10, 'distance_km': 5, 'scheduled_start': start, 'expected_delivery': start + timedelta(days=2), 'preferred_vehicle_id': truck.id})

    def test_office_form_knows_what_is_taken(self):
        first = self._first_booking(self.a.vehicle)
        self._login(self.a, 'manager')
        self.assertIn('data-foa-booking', self.url_open('/fleet/admin/requests/new').text)
        times = 'kind=truck&start=%s&end=%s' % tuple((datetime.now() + timedelta(days=d)).strftime('%Y-%m-%dT%H:%M') for d in (21, 22))
        busy = self.url_open('/fleet/admin/shipments/free?booking=new&' + times).json()['busy']['preferred_vehicle_id']
        self.assertEqual(busy[str(self.a.vehicle.id)], 'already booked')
        busy = self.url_open('/fleet/admin/shipments/free?booking=%d&%s' % (first.id, times)).json()['busy']['preferred_vehicle_id']
        self.assertNotIn(str(self.a.vehicle.id), busy, 'its own booking does not count')
        self.assertFalse(self.url_open('/fleet/admin/shipments/free?booking=new&kind=truck').json()['known'])

    def test_times_are_in_the_zone_of_the_person(self):
        self.a.portal.tz = 'Asia/Kathmandu'
        self._login(self.a, 'customer')
        data = self._booking()
        self.url_open('/fleet/my/requests/confirm', data=data)
        req = self.env['fleetops.shipment.request'].search([('customer_id', '=', self.a.customer.id)])
        typed = datetime.strptime(data['scheduled_start'], '%Y-%m-%dT%H:%M')
        self.assertEqual(req.scheduled_start, typed - timedelta(hours=5, minutes=45))

    def test_same_driver_as_last_time(self):
        self._login(self.a, 'customer')
        self.assertNotIn('name="same_driver"', self.url_open('/fleet/my/requests/new').text, 'nothing was delivered yet')
        self.a.shipment.with_context(skip=1).sudo().write({'status': 'delivered'})
        page = self.url_open('/fleet/my/requests/new').text
        self.assertIn('name="same_driver"', page)
        self.assertNotIn(self.a.driver.name, page, 'customers do not see names of drivers')
        self.url_open('/fleet/my/requests/confirm', data=self._booking(same_driver='1'))
        req = self.env['fleetops.shipment.request'].search([('customer_id', '=', self.a.customer.id)])
        self.assertEqual(req.wished_driver_id, self.a.driver)
        self._login(self.a, 'manager')
        self.assertIn('Asks for %s' % self.a.driver.name, self.url_open('/fleet/admin/approvals').text)

    def test_foreign_place_cannot_be_booked(self):
        secret = self.env['fleetops.location'].create({'name': 'Beta depot', 'company_id': self.b.company.id})
        self._login(self.a, 'customer')
        self.assertNotIn('Beta depot', self.url_open('/fleet/my/requests/new').text)
        stops = json.loads(self._booking()['stops_json'])
        stops[1]['location_id'] = secret.id
        page = self.url_open('/fleet/my/requests/quote', data=self._booking(stops_json=json.dumps(stops)))
        self.assertNotIn('Review your booking', page.text)
        self.assertNotIn('Beta depot', page.text)

    def test_add_a_place(self):
        self._login(self.a, 'customer')
        token = self._token('/fleet/my/requests/new')
        good = {'csrf_token': token, 'name': 'My shop', 'lat': '27.7', 'lng': '85.3'}
        self.assertIn('error', self.url_open('/fleet/my/places', data=dict(good, lat='nan')).json())
        self.assertIn('error', self.url_open('/fleet/my/places', data=dict(good, lat='200')).json())
        place = self.env['fleetops.location'].browse(self.url_open('/fleet/my/places', data=good).json()['id'])
        self.assertEqual((place.customer_id, place.company_id), (self.a.customer, self.a.company))

    @mute_logger('odoo.http')
    def test_customers_cannot_open_each_others_pages(self):
        self._login(self.b, 'customer')
        ship = self.a.shipment.id
        for url in ('/fleet/my/shipments/%d' % ship, '/fleet/my/shipments/%d/map' % ship, '/fleet/my/shipments/%d/invoice' % ship, '/fleet/my/shipments/%d/pay' % ship,
                    '/fleet/driver/trip/%d/map' % ship, '/fleet/billing'):
            self.assertEqual(self.url_open(url).status_code, 404, url)

    def test_account_page(self):
        self._login(self.a, 'customer')
        self.url_open('/fleet/my/account', data={'csrf_token': self._token('/fleet/my/account'), 'name': 'New Name', 'phone': '1', 'address': ''})
        self.assertEqual(self.a.customer.name, 'New Name')
        self.assertEqual(self.url_open('/fleet/my/account/data').json()['profile']['name'], 'New Name')
        self.url_open('/fleet/my/account/erase', data={'csrf_token': self._token('/fleet/my/account')})
        self.assertEqual(self.a.customer.activity_ids.user_id, self.a.owner)

    def test_open_link_cannot_take_over_a_customer_card(self):
        card = self.env['fleetops.customer'].create({'name': 'Known', 'email': 'known@example.com', 'phone': '555', 'company_id': self.a.company.id})
        invite = self.env['fleetops.customer.invite'].create({'company_id': self.a.company.id})
        self.authenticate(None, None)
        url = '/fleet/customer/join/%s' % invite.token
        self.url_open(url + '/submit', data={'csrf_token': self._token(url), 'name': 'Stranger', 'email': 'known@example.com',
                                             'password': 'long-enough', 'password_confirm': 'long-enough', 'terms': '1'})
        self.assertFalse(card.user_id)
        user = self.env['res.users'].search([('login', '=', 'known@example.com')])
        self.assertTrue(user.share)
        self.assertNotEqual(self.env['fleetops.customer'].search([('user_id', '=', user.id)]), card)

    def test_everyone_starts_on_the_right_page(self):
        for user, start in ((self.a.portal, '/fleet/my'), (self.a.driver_user, '/fleet/driver'), (self.a.manager, '/fleet/admin')):
            self.authenticate(None, None)
            page = self.url_open('/web/login', data={'csrf_token': self._token('/web/login'), 'login': user.login, 'password': user.name + '-password'})
            self.assertIn(start, page.url)

    # ---------------- drivers ----------------
    def test_driver_pages(self):
        self.a.shipment.action_confirm()
        self._login(self.a, 'driver')
        for url in ('/fleet/driver', '/fleet/driver/history', '/fleet/driver/costs', '/fleet/driver/trip/%d' % self.a.shipment.id):
            self.assertEqual(self.url_open(url).status_code, 200, url)
        page = self.url_open('/fleet/driver/trip/%d' % self.a.shipment.id).text
        self.assertNotIn('{:,.2f}'.format(self.a.shipment.estimated_cost), page, 'drivers do not see prices')
        self.url_open('/fleet/driver/costs', data={'csrf_token': self._token('/fleet/driver/costs'), 'category': 'fuel', 'amount': '1200', 'trip': self.a.shipment.id})
        cost = self.env['fleetops.expense'].search([('driver_id', '=', self.a.driver.id)])
        self.assertEqual((cost.amount, cost.state, cost.vehicle_id, cost.company_id), (1200, 'submitted', self.a.vehicle, self.a.company))

    def test_public_pages(self):
        self.authenticate(None, None)
        for url in ('/fleet/pricing', '/fleet/signup', '/fleet/privacy', '/fleet/terms'):
            self.assertEqual(self.url_open(url).status_code, 200, url)
        for url in ('/fleet/my', '/fleet/driver', '/fleet/billing', '/fleet/my/account/data'):
            self.assertIn('/web/login', self.url_open(url).url)

    def test_own_password_can_be_changed(self):
        self.a.owner.with_user(self.a.owner).change_password('alpha_owner-password', 'another-password')
        self.authenticate(self.a.owner.login, 'another-password')
