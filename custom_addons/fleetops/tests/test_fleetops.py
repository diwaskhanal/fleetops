from datetime import timedelta

from odoo import fields
from odoo.exceptions import UserError, ValidationError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install', 'fleetops')
class TestFleetops(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        cls.company = env.company
        groups = [env.ref('base.group_user').id, env.ref('fleetops.group_fleetops_manager').id]
        cls.manager = env['res.users'].with_context(no_reset_password=True).create({
            'name': 'Test Manager', 'login': 'fleetops_test_manager@example.com',
            'email': 'fleetops_test_manager@example.com', 'company_id': cls.company.id,
            'company_ids': [(6, 0, [cls.company.id])], 'group_ids': [(6, 0, groups)]})
        cls.loc_a, cls.loc_b, cls.loc_c, cls.loc_d = [
            env['fleetops.location'].create({'name': 'Test place %s' % n}) for n in 'ABCD']
        cls.vehicle = env['fleetops.vehicle'].create({
            'name': 'Test Truck', 'license_plate': 'TEST-001', 'vehicle_type': 'truck',
            'max_weight_capacity': 3000, 'fuel_efficiency': 8, 'daily_rate': 10000, 'hourly_rate': 1000,
            'company_id': cls.company.id})
        cls.driver = env['fleetops.driver'].create({
            'name': 'Test Driver', 'license_number': 'TEST-DL-1', 'company_id': cls.company.id,
            'can_drive_truck': True, 'can_drive_van': True, 'can_drive_bike': True})
        cls.customer = env['fleetops.customer'].create({
            'name': 'Test Customer', 'email': 'tc@example.com', 'phone': '9800000000', 'company_id': cls.company.id})

    def _shipment(self, days_from_now=10, days=2, **extra):
        start = fields.Datetime.now() + timedelta(days=days_from_now)
        vals = {'customer_id': self.customer.id, 'vehicle_id': self.vehicle.id, 'driver_id': self.driver.id,
                'origin_id': self.loc_a.id, 'destination_id': self.loc_b.id, 'weight': 100, 'distance_km': 80,
                'scheduled_start': start, 'expected_delivery': start + timedelta(days=days)}
        vals.update(extra)
        return self.env['fleetops.shipment'].create(vals)

    def _stops(self, spec):
        return [(0, 0, dict(sequence=(i + 1) * 10, **s)) for i, s in enumerate(spec)]

    # ---------------- pricing ----------------
    def test_duration_and_cost(self):
        ship = self._shipment(days=2)
        self.assertEqual(ship.booked_days, 2)
        self.assertEqual(ship.extra_hours, 0)
        parts = ship._cost_parts()
        self.assertAlmostEqual(parts['time'], 20000.0)
        self.assertAlmostEqual(parts['handling'], 100.0)
        self.assertAlmostEqual(ship.estimated_cost, parts['total'])

    def test_long_booking_discount(self):
        self.assertAlmostEqual(self._shipment(days=7)._cost_parts()['discount'], 0.10)

    def test_late_charge_is_capped_and_can_be_waived(self):
        ship = self._shipment(days=2)
        ship.write({'status': 'delivered', 'pod_delivered_at': ship.expected_delivery + timedelta(hours=5)})
        self.assertAlmostEqual(ship.overrun_hours, 4.5)
        self.assertAlmostEqual(ship.overrun_charge, min(4500.0, ship.estimated_cost * 0.2))
        self.assertAlmostEqual(ship.final_cost, ship.estimated_cost + ship.overrun_charge)
        ship.write({'overrun_waived': True})
        self.assertEqual(ship.overrun_charge, 0.0)
        self.assertAlmostEqual(ship.final_cost, ship.estimated_cost)

    # ---------------- stops ----------------
    def test_balanced_stops_set_the_route(self):
        ship = self._shipment(stop_ids=self._stops([
            dict(kind='pickup', location_id=self.loc_a.id, weight=100),
            dict(kind='dropoff', location_id=self.loc_b.id, weight=100, from_no=1)]))
        self.assertEqual(ship.origin_id, self.loc_a)
        self.assertEqual(ship.destination_id, self.loc_b)
        self.assertAlmostEqual(ship.weight, 100.0)

    def test_unbalanced_stops_are_refused(self):
        with self.assertRaises(ValidationError):
            self._shipment(stop_ids=self._stops([
                dict(kind='pickup', location_id=self.loc_a.id, weight=100),
                dict(kind='dropoff', location_id=self.loc_b.id, weight=90, from_no=1)]))

    def test_dropoff_must_say_which_pickup_when_there_are_two(self):
        with self.assertRaises(ValidationError):
            self._shipment(stop_ids=self._stops([
                dict(kind='pickup', location_id=self.loc_a.id, weight=50),
                dict(kind='pickup', location_id=self.loc_c.id, weight=10),
                dict(kind='dropoff', location_id=self.loc_b.id, weight=60)]))

    def test_failed_pickup_closes_linked_dropoff(self):
        ship = self._shipment(stop_ids=self._stops([
            dict(kind='pickup', location_id=self.loc_a.id, weight=50),
            dict(kind='dropoff', location_id=self.loc_b.id, weight=50, from_no=1),
            dict(kind='pickup', location_id=self.loc_c.id, weight=10),
            dict(kind='dropoff', location_id=self.loc_d.id, weight=10, from_no=3)]))
        s1, s2, s3, s4 = ship.stop_ids.sorted(lambda s: (s.sequence, s.id))
        self.assertEqual(s2.pickup_id, s1)
        self.assertEqual(s4.pickup_id, s3)
        ship.write({'status': 'in_transit'})
        s1.write({'state': 'done'})
        s2.write({'state': 'done'})
        s3.write({'state': 'skipped'})
        s3._after_change()
        self.assertEqual(s4.state, 'skipped')
        self.assertEqual(ship.status, 'delivered')

    # ---------------- locking and booking ----------------
    def test_delivered_shipment_is_locked(self):
        ship = self._shipment()
        ship.write({'status': 'delivered'})
        with self.assertRaises(UserError):
            ship.with_user(self.manager).write({'weight': 5})

    def test_cannot_move_status_backwards(self):
        ship = self._shipment()
        ship.write({'status': 'in_transit'})
        with self.assertRaises(UserError):
            ship.with_user(self.manager).write({'status': 'draft'})

    def test_double_booking_is_refused(self):
        first = self._shipment(days_from_now=20, days=2)
        first.action_confirm()
        with self.assertRaises(ValidationError):
            self._shipment(days_from_now=21, days=2)
        second = self._shipment(days_from_now=30, days=2)
        self.assertIn(self.vehicle, second.available_vehicle_ids)
        self.assertNotIn(self.vehicle, second.new({'scheduled_start': first.scheduled_start, 'expected_delivery': first.expected_delivery,
                                                   'company_id': first.company_id.id, 'weight': 10}).available_vehicle_ids)

    # ---------------- payments, ETA, SMS, history ----------------
    def test_payments_update_the_balance(self):
        ship = self._shipment()
        Payment = self.env['fleetops.payment']
        with self.assertRaises(ValidationError):
            Payment.create({'shipment_id': ship.id, 'amount': 0})
        Payment.create({'shipment_id': ship.id, 'amount': 1000})
        self.assertEqual(ship.payment_state, 'partial')
        self.assertAlmostEqual(ship.balance, ship.final_cost - 1000)
        Payment.create({'shipment_id': ship.id, 'amount': ship.final_cost - 1000, 'method': 'bank'})
        self.assertEqual(ship.payment_state, 'paid')
        self.assertAlmostEqual(ship.balance, 0.0)

    def test_eta_and_delay_flag(self):
        ship = self._shipment(days_from_now=0, days=2, stop_ids=self._stops([
            dict(kind='pickup', location_id=self.loc_a.id, weight=10),
            dict(kind='dropoff', location_id=self.loc_b.id, weight=10, from_no=1, leg_km=70)]))
        ship.write({'status': 'in_transit'})
        self.assertTrue(ship.eta_final)
        self.assertEqual(ship.eta_next_name, self.loc_a.name)
        self.assertFalse(ship.eta_delayed)
        ship.write({'expected_delivery': ship.scheduled_start + timedelta(minutes=30)})
        self.assertTrue(ship.eta_delayed)

    def test_sms_is_queued_with_country_code(self):
        cfg = self.env['fleetops.proof.config']._for_company(self.company)
        cfg.write({'sms_enabled': True, 'sms_country_code': '+977'})
        self._shipment()._notify_customer('in_transit')
        sms = self.env['fleetops.sms'].search([('phone', '=', '+9779800000000')])
        self.assertTrue(sms)
        self.assertEqual(sms[0].state, 'queued')

    def test_route_history_is_throttled(self):
        Position = self.env['fleetops.vehicle.position']
        self.vehicle._record_ping(27.7, 85.3)
        self.vehicle._record_ping(27.71, 85.31)
        self.assertEqual(Position.search_count([('vehicle_id', '=', self.vehicle.id)]), 1)
        self.assertAlmostEqual(self.vehicle.last_lat, 27.71)
        self.vehicle.sudo().last_ping_at = fields.Datetime.now() - timedelta(minutes=5)
        self.vehicle._record_ping(27.72, 85.32)
        self.assertEqual(Position.search_count([('vehicle_id', '=', self.vehicle.id)]), 2)

    # ---------------- company isolation ----------------
    def test_company_isolation(self):
        other = self.env['res.company'].create({'name': 'Other Test Co'})
        groups = [self.env.ref('base.group_user').id, self.env.ref('fleetops.group_fleetops_manager').id]
        outsider = self.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'Other Manager', 'login': 'other_mgr_test@example.com', 'email': 'other_mgr_test@example.com',
            'company_id': other.id, 'company_ids': [(6, 0, [other.id])], 'group_ids': [(6, 0, groups)]})
        ship = self._shipment()
        Shipment = self.env['fleetops.shipment']
        self.assertEqual(Shipment.with_user(outsider).search_count([('id', '=', ship.id)]), 0)
        self.assertEqual(Shipment.with_user(self.manager).search_count([('id', '=', ship.id)]), 1)
