from datetime import timedelta

from odoo import fields
from odoo.exceptions import UserError, ValidationError
from odoo.tests import Form, tagged

from ..models.routing import best_order, straight_line_km
from .common import FleetopsCommon


@tagged('post_install', '-at_install')
class TestPricing(FleetopsCommon):

    def _config(self, data):
        return self.env['fleetops.proof.config']._for_company(data.company)

    def test_each_company_has_its_own_prices(self):
        cfg = self._config(self.a)
        self.assertEqual(len(cfg.rate_ids), 3)
        cfg.fuel_price = 200
        cfg.rate_ids.filtered(lambda r: r.vehicle_type == 'truck').daily_rate = 5000
        self.assertEqual(self._config(self.b).fuel_price, 170)
        self.assertEqual(self._config(self.b)._rates()['truck']['daily_rate'], 10000)

    def test_price_by_hand(self):
        cfg = self._config(self.a)
        parts = cfg._price_parts({'fuel_efficiency': 8, 'daily_rate': 10000, 'hourly_rate': 1000}, 100, 80, 3, 2)
        # fuel 80 / 8 * 170 = 1700; time 3 * 10000 + 2 * 1000 = 32000, minus 5%; handling 100 * 1
        self.assertAlmostEqual(parts['total'], 1700 + 32000 * 0.95 + 100, places=2)

    def test_request_and_shipment_use_the_same_calculation(self):
        start = fields.Datetime.now() + timedelta(days=60)
        req = self.env['fleetops.shipment.request'].create({
            'customer_id': self.a.customer.id, 'company_id': self.a.company.id, 'vehicle_type': 'truck', 'weight': 100,
            'distance_km': 80, 'origin_id': self.loc_a.id, 'destination_id': self.loc_b.id,
            'scheduled_start': start, 'expected_delivery': start + timedelta(days=2)})
        self.assertAlmostEqual(req.estimated_cost, self.a.shipment.estimated_cost, places=2)

    def test_tax_and_invoice_add_up(self):
        self._config(self.a).tax_percent = 13
        ship = self._make_shipment(self.a, 40)
        self.assertAlmostEqual(ship.final_cost, ship.estimated_cost * 1.13, places=2)
        inv = ship.get_invoice_data()
        self.assertAlmostEqual(inv['fuel'] + inv['rental'] - inv['discount_amt'] + inv['handling'] + inv['late'] + inv['tax'], inv['total'], places=2)

    def test_changed_prices_do_not_change_old_invoices(self):
        before = self.a.shipment.get_invoice_data()
        cfg = self._config(self.a)
        cfg.write({'fuel_price': 999, 'handling_rate': 50, 'tax_percent': 13})
        self.a.vehicle.write({'daily_rate': 1})
        self.env.flush_all()
        self.env.invalidate_all()
        self.assertEqual(self.a.shipment.get_invoice_data(), before)

    def test_bad_settings_are_refused(self):
        cfg = self._config(self.a)
        for vals in ({'fuel_price': -1}, {'tax_percent': 101}, {'tier_ids': [(0, 0, {'min_days': 5, 'percent': 150})]}):
            with self.assertRaises(ValidationError), self.cr.savepoint():
                cfg.write(vals)


@tagged('post_install', '-at_install')
class TestRoutes(FleetopsCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.loc_a.write({'lat': 27.7172, 'lng': 85.3240})   # Kathmandu
        cls.loc_b.write({'lat': 28.2096, 'lng': 83.9856})   # Pokhara
        cls.loc_c.write({'lat': 27.6833, 'lng': 84.4333})   # Bharatpur, between the two

    def _stops(self, *rows):
        return [(5, 0, 0)] + [(0, 0, {'sequence': i * 10, 'kind': kind, 'location_id': loc.id, 'weight': weight, 'from_no': from_no})
                              for i, (kind, loc, weight, from_no) in enumerate(rows, 1)]

    def test_known_distance(self):
        self.assertAlmostEqual(straight_line_km((27.7172, 85.3240), (28.2096, 83.9856)), 142.6, delta=1.5)
        self.assertEqual(straight_line_km((10, 10), (10, 10)), 0)

    def test_best_order_respects_pickups(self):
        # the drop-off at index 1 needs the pickup at index 3, although it is closer
        points = [(0, 0), (0, 1), (0, 2), (0, 3)]
        self.assertEqual(best_order(points, {1: 3})[0], [0, 2, 3, 1])
        self.assertEqual(best_order(points, {1: 0})[0], [0, 1, 2, 3])
        self.assertEqual(best_order([], {})[0], [])

    def test_ten_stops_are_fast(self):
        import random
        import time
        rnd = random.Random(4)
        points = [(rnd.random(), rnd.random()) for _i in range(10)]
        begin = time.time()
        self.assertEqual(sorted(best_order(points, {})[0]), list(range(10)))
        self.assertLess(time.time() - begin, 8)

    def test_calculate_and_reorder(self):
        ship = self.a.shipment
        ship.write({'stop_ids': self._stops(('pickup', self.loc_a, 100, 0), ('dropoff', self.loc_b, 50, 1), ('dropoff', self.loc_c, 50, 1))})
        ship.action_calculate_distances()
        before = ship.distance_km
        self.assertGreater(before, 200)
        self.assertEqual(ship.route_source, 'estimate')
        ship.action_suggest_order()
        self.assertEqual(ship._ordered_stops().location_id.ids, [self.loc_a.id, self.loc_c.id, self.loc_b.id])
        self.assertLess(ship.distance_km, before)
        self.assertAlmostEqual(ship.distance_km, sum(ship.stop_ids.mapped('leg_km')), places=1)
        self.assertEqual(len(ship._map_data()['stops']), 3)

    def test_missing_position_is_explained(self):
        self.loc_b.write({'lat': 0, 'lng': 0})
        with self.assertRaisesRegex(UserError, 'Place B'):
            self.a.shipment.action_calculate_distances()

    def test_route_is_locked_on_the_road(self):
        self.a.shipment.sudo().action_confirm()
        self.a.shipment.with_context(fleetops_skip_inspection=True)
        self.env.cr.execute("UPDATE fleetops_shipment SET status = 'in_transit' WHERE id = %s", [self.a.shipment.id])
        self.a.shipment.invalidate_recordset()
        with self.assertRaises(UserError):
            self.a.shipment.action_calculate_distances()

    def test_map_data_has_no_private_details(self):
        self.loc_a.write({'contact_name': 'Secret Person', 'contact_phone': '9812345678'})
        text = str(self.a.shipment._map_data())
        for secret in ('Secret Person', '9812345678', str(self.a.customer.phone), self.a.customer.name):
            self.assertNotIn(secret, text)

    def test_customer_place_is_private(self):
        Location = self.env['fleetops.location']
        mine = Location.create({'name': 'My shop', 'company_id': self.a.company.id, 'customer_id': self.a.customer.id})
        second = self.env['fleetops.customer'].create({'name': 'Second', 'company_id': self.a.company.id})
        self.assertIn(mine, Location.search(Location._portal_domain(self.a.customer)))
        self.assertNotIn(mine, Location.search(Location._portal_domain(second)))
        self.assertNotIn(mine, Location.search(Location._portal_domain(self.b.customer)))
        self.assertFalse(Location.with_user(self.b.manager).search([('id', '=', mine.id)]))

    def test_manager_can_use_the_forms(self):
        manager = self.env(user=self.a.manager, context=dict(self.env.context, allowed_company_ids=self.a.company.ids))
        start = fields.Datetime.now() + timedelta(days=80)
        with Form(manager['fleetops.shipment']) as form:
            form.scheduled_start = start
            form.expected_delivery = start + timedelta(days=1)
            form.vehicle_id = self.a.vehicle.with_env(manager)
            form.driver_id = self.a.driver.with_env(manager)
            form.customer_id = self.a.customer.with_env(manager)
            form.origin_id = self.loc_a.with_env(manager)
            form.destination_id = self.loc_b.with_env(manager)
            form.weight = 10
        self.assertEqual(form.record.company_id, self.a.company)
        self.assertGreater(form.record.estimated_cost, 0)
