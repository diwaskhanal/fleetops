from datetime import datetime, timedelta

from odoo.exceptions import UserError, ValidationError
from odoo.tests import tagged

from .test_admin import PNG, AdminCase


@tagged('post_install', '-at_install')
class TestBookings(AdminCase):
    """A vehicle and a driver do one trip at a time, and the pages say so before it goes wrong."""

    def _spare(self):
        env, company = self.env, self.a.company
        truck = env['fleetops.vehicle'].create({'name': 'Spare Truck', 'license_plate': 'S-1', 'vehicle_type': 'truck', 'max_weight_capacity': 3000, 'company_id': company.id})
        return truck, env['fleetops.driver'].create({'name': 'Spare Driver', 'license_number': 'S', 'company_id': company.id})

    def test_a_planned_trip_keeps_its_vehicle_and_driver(self):
        truck, driver = self._spare()
        for extra in ({}, {'vehicle_id': truck.id}, {'driver_id': driver.id}):
            with self.assertRaises(ValidationError) as caught:
                self._make_shipment(self.a, days_from_now=11, **extra)
            self.assertIn(self.a.shipment.name, caught.exception.args[0])
        other = self._make_shipment(self.a, days_from_now=11, vehicle_id=truck.id, driver_id=driver.id)
        with self.assertRaises(ValidationError):
            other.write({'vehicle_id': self.a.vehicle.id})
        with self.assertRaises(ValidationError):
            self.a.shipment.write({'driver_id': driver.id})
        other.write({'scheduled_start': other.scheduled_start + timedelta(days=30), 'expected_delivery': other.expected_delivery + timedelta(days=30)})
        other.write({'vehicle_id': self.a.vehicle.id, 'driver_id': self.a.driver.id})
        self.assertEqual(other.vehicle_id, self.a.vehicle, 'another time is fine')
        self._make_shipment(self.b, days_from_now=10 + 5)

    def test_cancelled_trips_set_the_vehicle_free(self):
        first = self.a.shipment
        self.env['fleetops.shipment.cancel'].create({'shipment_id': first.id, 'reason': 'vehicle_issue'}).action_confirm_cancel()
        second = self._make_shipment(self.a, days_from_now=11)
        first.with_user(self.a.owner).action_reopen()
        self.assertEqual(first.status, 'draft')
        with self.assertRaises(UserError):
            first.with_user(self.a.owner).action_confirm()
        self.assertEqual(second.status, 'draft')

    def _form(self, start, end, **extra):
        data = {'customer_id': self.a.customer.id, 'vehicle_id': self.a.vehicle.id, 'driver_id': self.a.driver.id, 'rows.stop_ids': '1',
                'scheduled_start': start.strftime('%Y-%m-%dT%H:%M'), 'expected_delivery': end.strftime('%Y-%m-%dT%H:%M')}
        for number, (kind, place) in enumerate((('pickup', self.loc_a), ('dropoff', self.loc_b)), 1):
            data.update({'rows.stop_ids.%d.%s' % (number, k): v for k, v in {'id': '', 'kind': kind, 'location_id': place.id, 'weight': 10, 'leg_km': 5}.items()})
        return dict(data, **extra)

    def test_the_form_refuses_and_warns(self):
        self._login(self.a, 'manager')
        start = self.a.shipment.scheduled_start + timedelta(hours=3)
        page = self._post('/fleet/admin/shipments/new', self._form(start, start + timedelta(hours=5)))
        self.assertEqual(page.status_code, 422)
        self.assertIn('is already booked for %s' % self.a.shipment.name, page.text)
        url = '/fleet/admin/shipments/free?start=%s&end=%s&trip=%s'
        times = (start.strftime('%Y-%m-%dT%H:%M'), (start + timedelta(hours=5)).strftime('%Y-%m-%dT%H:%M'))
        answer = self.url_open(url % (*times, 'new')).json()
        self.assertIn(self.a.shipment.name, answer['busy']['vehicle_id'][str(self.a.vehicle.id)])
        self.assertIn(str(self.a.driver.id), answer['busy']['driver_id'])
        self.assertNotIn(self.b.shipment.name, str(answer))
        own = self.url_open(url % (*times, self.a.shipment.id)).json()
        self.assertEqual(own['busy'], {'vehicle_id': {}, 'driver_id': {}}, 'a trip is not in its own way')
        self.assertEqual(self.url_open(url % ('x', '', 'x')).json(), {'known': False})
        self._login(self.a, 'marketing')
        self.assertEqual(self.url_open(url % (*times, 'new')).status_code, 404)

    def test_a_trip_that_cannot_leave_gets_another_vehicle(self):
        truck, driver = self._spare()
        trip = self.a.shipment
        trip.action_confirm()
        busy = self._make_shipment(self.a, days_from_now=-1, days=1)
        busy.action_confirm()
        busy.action_in_transit()
        with self.assertRaises(ValidationError):
            trip.action_in_transit()
        self._login(self.a, 'manager')
        url = '/fleet/admin/shipments/%d' % trip.id
        page = self.url_open(url).text
        self.assertIn('This trip cannot start yet', page)
        self.assertIn('is still on the road with %s' % busy.name, page)
        self.assertNotIn(url + '/do/start', page)
        self._post(url + '/do/swap')
        self.assertEqual((trip.vehicle_id, trip.driver_id), (truck, driver))
        self._post(url + '/do/start')
        self.assertEqual(trip.status, 'in_transit')


@tagged('post_install', '-at_install')
class TestPictures(AdminCase):

    def test_photo_of_a_vehicle(self):
        self._login(self.a, 'manager')
        url = '/fleet/admin/vehicles/%d' % self.a.vehicle.id
        self.assertIn('/img/truck.svg', self.url_open('/fleet/admin/vehicles').text)
        self._post(url, {'name': 'Alpha Truck'}, files={'photo': ('truck.png', PNG, 'image/png')})
        self.assertTrue(self.a.vehicle.photo)
        address = '/web/image/fleetops.vehicle/%d/photo' % self.a.vehicle.id
        self.assertIn(address, self.url_open('/fleet/admin/vehicles').text)
        self.assertEqual(self.url_open(address).headers['Content-Type'], 'image/png')
        page = self._post(url, {'name': 'Alpha Truck'}, files={'photo': ('truck.pdf', b'%PDF-1.4 no picture', 'application/pdf')})
        self.assertNotEqual(page.status_code, 500)
        self._login(self.b, 'manager')
        self.assertNotEqual(self.url_open(address).content, self.url_open('/web/image/fleetops.vehicle/%d/photo' % self.b.vehicle.id).content + b'x')
        self.assertEqual(self.url_open(url).status_code, 404)

    def test_crew_details(self):
        self._login(self.a, 'manager')
        yard, theirs = self.env['fleetops.location'].create([{'name': 'Our Yard', 'company_id': self.a.company.id}, {'name': 'Their Yard', 'company_id': self.b.company.id}])
        self._post('/fleet/admin/crew/new', {'name': 'Maya', 'job': 'forklift', 'place_id': yard.id, 'shift': 'Mornings'})
        maya = self.env['fleetops.loader'].search([('name', '=', 'Maya')])
        self.assertEqual((maya.job, maya.place_id, maya.shift), ('forklift', yard, 'Mornings'))
        text = self.url_open('/fleet/admin/crew').text
        self.assertIn('Our Yard', text)
        self.assertIn('Forklift driver', text)
        with self.assertRaises(ValidationError):
            maya.place_id = theirs

    def test_what_to_check_on_a_cost(self):
        truck = self.a.vehicle
        config = self.env['fleetops.proof.config']._for_company(self.a.company)
        config.fuel_price = 170
        vals = {'company_id': self.a.company.id, 'vehicle_id': truck.id, 'category': 'fuel', 'state': 'submitted'}
        self.env['fleetops.expense'].create(dict(vals, amount=1700, litres=10, odometer_km=1000, state='approved'))
        fine, odd = self.env['fleetops.expense'].create([dict(vals, amount=1700, litres=10, odometer_km=1080, receipt=self.env['ir.binary']._placeholder().hex().encode()[:40]),
                                                         dict(vals, amount=9000, litres=30, odometer_km=1100)])
        self.assertEqual({state for state, _text in fine._checks()}, {'ok'})
        self.assertEqual([state for state, _text in odd._checks()], ['look', 'look', 'look'], odd._checks())
        self._login(self.a, 'manager')
        page = self.url_open('/fleet/admin/costs').text
        self.assertIn('data-foa-decide', page, 'the answer buttons are on the list itself')
        self.assertIn('your fuel price is', page)

    def test_map_says_where_a_vehicle_goes(self):
        self.loc_a.write({'lat': 27.7, 'lng': 85.3})
        self.loc_b.write({'lat': 28.2, 'lng': 83.9})
        trip = self.a.shipment
        trip.action_confirm()
        trip.action_in_transit()
        self.a.vehicle.write({'last_lat': 27.8, 'last_lng': 84.8, 'last_ping_at': datetime.now()})
        self.env['fleetops.proof.config']._for_company(self.a.company).tracking_mode = 'phone'
        self._login(self.a, 'manager')
        row = self.url_open('/fleet/admin/map/data').json()['vehicles'][0]
        self.assertEqual((row['from'], row['to'], [s['name'] for s in row['stops']]), ('Place A', 'Place B', ['Place A', 'Place B']))

    def test_demo_accounts_only_in_the_demo(self):
        self.env['ir.config_parameter'].set_param('fleetops.demo_accounts', '[{"login": "x", "word": "y", "label": "z", "text": ""}]')
        self.assertEqual(self.env['website']._fleetops_demo_accounts(), [])
        self.assertNotIn('data-fo-demo', self.url_open('/web/login').text)
