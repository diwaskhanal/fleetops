from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged
from odoo.tools import mute_logger

from .common import FleetopsCommon

RULES = ('odoo.addons.base.models.ir_rule', 'odoo.addons.base.models.ir_model')


@tagged('post_install', '-at_install')
class TestSubscription(FleetopsCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Plan = cls.env['fleetops.plan']
        npr = cls.env.ref('base.NPR')
        cls.small, cls.big = Plan.create([
            {'name': 'Small', 'monthly_price': 1000, 'currency_id': npr.id, 'trial_days': 14, 'max_vehicles': 1, 'max_drivers': 1,
             'max_shipments': 2, 'has_online_payments': False, 'has_route_planning': False},
            {'name': 'Big', 'monthly_price': 3000, 'currency_id': npr.id, 'trial_days': 14}])
        cls.sub = cls.env['fleetops.subscription']._start_trial(cls.a.company, cls.small)
        cls.today = fields.Date.context_today(cls.sub)

    def _run(self, day):
        """Let the daily job run on another day."""
        self.env['fleetops.subscription']._cron_daily(today=day)

    def _pay(self):
        self.sub._open_invoice()._mark_paid(note='test')

    def test_company_without_a_plan_is_not_limited(self):
        self.assertTrue(self.b.company._fleet_has_feature('sms'))
        self.env['fleetops.vehicle'].create([
            {'name': 'V%d' % i, 'license_plate': 'V-%d' % i, 'vehicle_type': 'van', 'company_id': self.b.company.id} for i in range(5)])

    def test_limits(self):
        with self.assertRaisesRegex(UserError, '1 vehicles'):
            self.env['fleetops.vehicle'].create({'name': 'X', 'license_plate': 'X-1', 'vehicle_type': 'van', 'company_id': self.a.company.id})
        with self.assertRaises(UserError):
            self.env['fleetops.driver'].create({'name': 'X', 'license_number': 'X-1', 'company_id': self.a.company.id})
        self._make_shipment(self.a, 30)
        with self.assertRaisesRegex(UserError, 'shipments'):
            self._make_shipment(self.a, 50)

    def test_features(self):
        self.assertFalse(self.a.company._fleet_has_feature('online_payments'))
        with self.assertRaisesRegex(UserError, 'not part of your plan'):
            self.a.shipment.action_suggest_order()

    def test_full_life_of_a_subscription(self):
        end = self.today + timedelta(days=14)
        self.assertEqual((self.sub.state, self.sub.date_end), ('trial', end))
        self._run(end - timedelta(days=8))
        self.assertFalse(self.sub.invoice_ids)
        self._run(end - timedelta(days=7))
        self._run(end - timedelta(days=6))
        self.assertEqual(len(self.sub.invoice_ids), 1, 'one invoice, however often the job runs')
        self._run(end)
        self.assertEqual(self.sub.state, 'trial')
        self._run(end + timedelta(days=1))
        self.assertEqual(self.sub.state, 'past_due')
        self._make_shipment(self.a, 30)   # still allowed in the grace period
        self._run(end + timedelta(days=8))
        self.assertEqual(self.sub.state, 'suspended')
        with self.assertRaisesRegex(UserError, 'paused'):
            self._make_shipment(self.a, 50)
        self.a.shipment.action_confirm()   # existing work goes on
        self._pay()
        self.assertEqual(self.sub.state, 'active')
        self.assertGreaterEqual((self.sub.date_end - self.today).days, 28)

    def test_paying_twice_counts_once(self):
        invoice = self.sub.subscribe_now()
        invoice._mark_paid(note='a')
        end = self.sub.date_end
        invoice._mark_paid(note='b')
        self.assertEqual(self.sub.date_end, end)

    def test_paying_during_the_trial_keeps_the_free_days(self):
        end = self.sub.date_end
        self.sub.subscribe_now()
        self._pay()
        self.assertEqual(self.sub.date_end, self.sub._next_end(end))

    def test_month_end(self):
        self.sub.billing_day = 31
        day = fields.Date.to_date
        self.assertEqual(self.sub._next_end(day('2027-01-31')), day('2027-02-28'))
        self.assertEqual(self.sub._next_end(day('2027-02-28')), day('2027-03-31'))

    def test_upgrade_needs_payment_first(self):
        self.sub.subscribe_now()
        self._pay()
        invoice = self.sub.choose_plan(self.big)
        self.assertEqual(self.sub.plan_id, self.small, 'nothing changes before the payment')
        self.assertLess(invoice.amount, 3000)
        self.assertGreaterEqual(invoice.amount, 2000)
        invoice._mark_paid(note='test')
        self.assertEqual(self.sub.plan_id, self.big)
        self.assertEqual(self.sub.date_end, self.sub._next_end(self.today))

    def test_downgrade_waits_for_the_next_period(self):
        self.sub.plan_id = self.big
        self.sub.subscribe_now()
        self._pay()
        self.assertFalse(self.sub.choose_plan(self.small))
        self.assertEqual((self.sub.plan_id, self.sub.next_plan_id), (self.big, self.small))
        self._run(self.sub.date_end - timedelta(days=3))
        self.assertEqual(self.sub._open_invoice().amount, 1000)
        self._pay()
        self.assertEqual((self.sub.plan_id, self.sub.next_plan_id), (self.small, self.env['fleetops.plan']))

    def test_changing_the_plan_in_the_trial_is_free(self):
        self.assertFalse(self.sub.choose_plan(self.big))
        self.assertEqual((self.sub.plan_id, self.sub.state), (self.big, 'trial'))

    def test_stop_and_start_again(self):
        self.sub.subscribe_now()
        self.sub.set_cancel(True)
        self.assertFalse(self.sub._open_invoice())
        self._run(self.sub.date_end)
        self.assertEqual(self.sub.state, 'trial')
        self._run(self.sub.date_end + timedelta(days=1))
        self.assertEqual(self.sub.state, 'cancelled')
        self.assertFalse(self.a.company._fleet_is_active())
        self.sub.choose_plan(self.big)._mark_paid(note='test')
        self.assertEqual((self.sub.state, self.sub.plan_id), ('active', self.big))

    @mute_logger(*RULES)
    def test_who_may_do_what(self):
        self.assertTrue(self.sub.with_user(self.a.owner).subscribe_now())
        for user in (self.a.manager, self.b.owner):
            with self.assertRaises(AccessError):
                self.sub.with_user(user).subscribe_now()
        owner = self.sub.with_user(self.a.owner)
        with self.assertRaises(AccessError):
            owner.write({'date_end': '2099-01-01'})
        with self.assertRaises(AccessError):
            owner._open_invoice().with_user(self.a.owner).write({'state': 'paid'})
        with self.assertRaises(AccessError):
            owner._open_invoice().with_user(self.a.owner).action_mark_paid()
        with self.assertRaises(AccessError):
            self.small.with_user(self.a.owner).write({'monthly_price': 1})
        self.assertFalse(self.env['fleetops.subscription'].with_user(self.b.owner).search([]))

    @mute_logger(*RULES)
    def test_platform_team_sees_usage_but_no_content(self):
        staff = self._make_user(self.env.ref('base.main_company'), 'platform_staff', ['base.group_user', 'fleetops.group_fleetops_platform'])
        row = self.sub.with_user(staff)
        self.assertEqual((row.company_id.name, row.vehicle_count, row.shipment_count), ('Alpha', 1, 1))
        for model in ('fleetops.shipment', 'fleetops.customer', 'fleetops.payment', 'fleetops.vehicle.position'):
            with self.assertRaises(AccessError):
                self.env[model].with_user(staff).search([])
        self.sub.subscribe_now()
        self.sub._open_invoice().with_user(staff).action_mark_paid()
        self.assertEqual(self.sub.state, 'active')


@tagged('post_install', '-at_install')
class TestDailyWork(FleetopsCommon):

    def test_document_reminders_come_once_per_step(self):
        today = fields.Date.context_today(self.env.user)
        doc = self.env['fleetops.document'].create({
            'company_id': self.a.company.id, 'vehicle_id': self.a.vehicle.id, 'doc_type': 'insurance', 'expiry_date': today + timedelta(days=30)})
        Document = self.env['fleetops.document']

        def count():
            return len(doc.activity_ids.filtered(lambda a: a.user_id == self.a.manager))
        for day, expected in ((-1, 0), (0, 1), (1, 1), (23, 2), (24, 2), (30, 3), (40, 3)):
            Document._cron_remind(today=today + timedelta(days=day))
            self.assertEqual(count(), expected, 'day %s' % day)
        self.assertFalse(doc.activity_ids.filtered(lambda a: a.user_id.company_id == self.b.company))
        doc.expiry_date = today + timedelta(days=400)
        self.assertFalse(doc.activity_ids)

    def test_vehicle_report(self):
        ship = self.a.shipment
        self.env['fleetops.expense'].create([
            {'company_id': self.a.company.id, 'vehicle_id': self.a.vehicle.id, 'shipment_id': ship.id, 'amount': 500, 'state': state}
            for state in ('approved', 'submitted')])
        self.env.flush_all()
        self.env.cr.execute("UPDATE fleetops_shipment SET status = 'delivered', pod_delivered_at = now() at time zone 'UTC' WHERE id = %s", [ship.id])
        rows = self.env['fleetops.vehicle.report'].with_user(self.a.manager).search([('vehicle_id', '=', self.a.vehicle.id)])
        self.assertAlmostEqual(sum(rows.mapped('income')), ship.estimated_cost, places=2)
        self.assertAlmostEqual(sum(rows.mapped('trip_costs')), 500, places=2)
        self.assertAlmostEqual(sum(rows.mapped('profit')), ship.estimated_cost - 500, places=2)
        self.assertFalse(self.env['fleetops.vehicle.report'].with_user(self.b.manager).search([('vehicle_id', '=', self.a.vehicle.id)]))

    def test_dashboard_numbers(self):
        data = self.env['fleetops.dashboard'].with_user(self.a.manager).get_data()
        self.assertEqual((data['total'], data['company']), (1, 'Alpha'))
        self.assertEqual(self.env['fleetops.dashboard'].with_user(self.a.driver_user).get_data(), {'manager': False})

    def test_personal_data_download_and_erase(self):
        customer = self.a.customer
        data = customer._personal_data()
        self.assertEqual(data['profile']['phone'], '9800000000')
        self.assertEqual(len(data['shipments']), 1)
        owner = customer.with_user(self.a.owner)
        with self.assertRaises(AccessError):
            customer.with_user(self.a.manager).action_erase_personal_data()
        with self.assertRaisesRegex(UserError, 'open shipments'):
            owner.action_erase_personal_data()
        self.env.cr.execute("UPDATE fleetops_shipment SET status = 'delivered', pod_received_by = 'Alpha Customer' WHERE id = %s", [self.a.shipment.id])
        self.env.invalidate_all()
        owner.action_erase_personal_data()
        self.env.flush_all()
        self.assertFalse(self.a.portal.active)
        for table, column in (('fleetops_customer', 'name'), ('fleetops_customer', 'phone'), ('fleetops_customer', 'email'),
                              ('res_users', 'login'), ('res_partner', 'name'), ('res_partner', 'email'), ('fleetops_shipment', 'pod_received_by'),
                              ('mail_message', 'body')):
            self.env.cr.execute("SELECT * FROM %s WHERE %s::text ILIKE '%%alpha%%customer%%'" % (table, column))
            self.assertFalse(self.env.cr.dictfetchall(), '%s.%s' % (table, column))

    def test_attempt_counter(self):
        Limit = self.env['fleetops.rate.limit'].sudo()
        self.assertEqual([Limit._allow('t', '1.2.3.4', 2, 60) for _i in range(3)], [True, True, False])
        self.assertTrue(Limit._allow('t', '5.6.7.8', 2, 60))
        self.assertFalse(Limit.search([('key', 'ilike', '1.2.3')]), 'addresses are not stored')

    def test_sms_address_must_be_public(self):
        from ..models.sms import check_public_url
        for url in ('http://example.com', 'https://127.0.0.1/x', 'https://10.0.0.5', 'https://[::1]/', 'https://169.254.169.254/latest', 'ftp://x', ''):
            with self.assertRaises(ValueError):
                check_public_url(url)
