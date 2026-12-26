from odoo.exceptions import AccessError
from odoo.tests import tagged

from .test_admin import AdminCase


@tagged('post_install', '-at_install')
class TestBell(AdminCase):

    def _news(self, user):
        return self.env['fleetops.notice'].search([('user_id', '=', user.id)]).mapped('text')

    def test_trip_news(self):
        ship = self.a.shipment
        ship.with_user(self.a.manager).action_confirm()
        self.assertEqual(self._news(self.a.driver_user), ['You have a new trip'])
        self.assertEqual(self._news(self.a.portal), ['Your delivery is planned'])
        ship.with_user(self.a.driver_user).sudo().write({'status': 'in_transit'})
        ship.with_user(self.a.driver_user).sudo().write({'status': 'delivered'})
        self.assertEqual(self._news(self.a.portal)[:2], ['Your delivery has arrived', 'Your delivery is on its way'])
        self.assertEqual(len(self._news(self.a.driver_user)), 1, 'no news about what you did yourself')
        ship.with_user(self.a.portal).sudo().write({'rating': 5, 'rating_note': 'Great'})
        for user in (self.a.owner, self.a.manager, self.a.marketing):
            self.assertEqual(self._news(user), ['Alpha Customer gave 5 of 5 stars'])
        for user in (self.b.owner, self.b.driver_user, self.b.portal):
            self.assertFalse(self._news(user), 'nothing for another company')

    def test_answers(self):
        records = self._records(self.a)
        records['costs'].driver_id = self.a.driver
        self.env['fleetops.notice'].search([]).unlink()
        records['costs'].with_user(self.a.manager).action_approve()
        records['issues'].with_user(self.a.manager).action_decide_wait()
        self.assertEqual(set(self._news(self.a.driver_user)), {'Your cost was approved', 'Please wait at the stop'})
        records['requests'].with_user(self.a.manager).write({'status': 'rejected'})
        self.assertIn('Your booking was declined', self._news(self.a.portal))

    def test_another_driver(self):
        user = self._make_user(self.a.company, 'second', ['base.group_user', 'fleetops.group_fleetops_driver'])
        second = self.env['fleetops.driver'].create({'name': 'Second', 'license_number': 'DL-2', 'user_id': user.id, 'company_id': self.a.company.id})
        self.a.shipment.action_confirm()
        self.a.shipment.driver_id = second
        self.assertEqual(self._news(user), ['You have a new trip'])
        self.assertEqual(self._news(self.a.driver_user)[0], 'Somebody else drives this trip now')

    def test_bell_for_every_role(self):
        self._records(self.a)
        room = self.env['fleetops.chat']._room(self.a.company, 'everyone')
        room._say(self.a.marketing, 'Lunch at one')
        for who in ('owner', 'manager', 'marketing', 'driver', 'customer'):
            self._login(self.a, who)
            count = self.url_open('/fleet/bell/count').json()
            page = self.url_open('/fleet/bell').text
            self.assertEqual('Waiting for you' in page, who in ('owner', 'manager'), who)
            self.assertEqual('Lunch at one' in page, who not in ('marketing', 'customer'), who)
            self.assertEqual(count['waiting'], 4 if who in ('owner', 'manager') else 0, who)
            after = self.url_open('/fleet/bell/count').json()
            self.assertEqual(after['bell'], after['waiting'] + after['total'], 'the lines were seen')
        with self.assertRaises(AccessError):
            self.env['fleetops.notice'].with_user(self.a.owner).search([])
        self.authenticate(None, None)
        self.assertIn('/web/login', self.url_open('/fleet/bell').url)

    def test_new_dot_only_once(self):
        self.a.shipment.action_confirm()
        self._login(self.a, 'driver')
        self.assertIn('foa-news-new', self.url_open('/fleet/bell').text)
        self.assertNotIn('foa-news-new', self.url_open('/fleet/bell').text)


@tagged('post_install', '-at_install')
class TestSearch(AdminCase):

    def _find(self, q, inline=True):
        page = self.url_open('/fleet/search?q=%s%s' % (q, '&inline=1' if inline else ''))
        self.assertEqual(page.status_code, 200, q)
        return page.text

    def test_everybody_finds_only_their_own(self):
        self.a.shipment.action_confirm()
        secret = self.b.shipment.name
        for who in ('owner', 'manager'):
            self._login(self.a, who)
            for q, url in ((self.a.shipment.name, 'shipments/%d' % self.a.shipment.id), ('Alpha+Truck', 'vehicles/%d' % self.a.vehicle.id), ('place+to+place', 'shipments/%d' % self.a.shipment.id),
                           ('approvals', 'approvals"'), ('Alpha+Customer', 'customers/%d' % self.a.customer.id)):
                self.assertIn('/fleet/admin/' + url, self._find(q), (who, q))
            text = self._find('Beta', False) + self._find('Beta')
            self.assertNotIn('Beta Truck', text)
            self.assertNotIn('Beta Customer', text)
        self._login(self.a, 'marketing')
        self.assertIn('Alpha Customer', self._find('Alpha'))
        for word in ('Alpha Truck', 'Alpha Driver', '/shipments/'):
            self.assertNotIn(word, self._find('Alpha'))
        self.assertNotIn('/shipments/', self._find(self.a.shipment.name))
        for who, url in (('driver', '/fleet/driver/trip/'), ('customer', '/fleet/my/shipments/')):
            self._login(self.a, who)
            self.assertIn('%s%d' % (url, self.a.shipment.id), self._find(self.a.shipment.name), who)
            self.assertNotIn('%s%d"' % (url, self.b.shipment.id), self._find(secret) + self._find('place'), who)
            self.assertNotIn('/fleet/admin', self._find('place') + self._find('a+'), who)
            self.assertIn('foa-side', self._find('Place', False))

    def test_only_owners_find_tasks(self):
        self.env['fleetops.task'].create({'name': 'Secret plan', 'company_id': self.a.company.id})
        for who in ('owner', 'manager'):
            self._login(self.a, who)
            self.assertEqual('/tasks/' in self._find('Secret+plan'), who == 'owner', who)

    def test_strange_words(self):
        self._login(self.a, 'owner')
        for q in ('', 'a', 'to', '%25', '_', "'%22%3Cb%3E", 'x' * 300, '+++'):
            self.assertNotIn('<b>', self._find(q).replace('<b class', ''), q)
            self._find(q, False)

    def test_platform_team(self):
        plan = self.env.ref('fleetops.plan_business')
        self.env['fleetops.subscription']._start_trial(self.a.company, plan)
        user = self._make_user(self.env.ref('base.main_company'), 'platform', ['base.group_user', 'fleetops.group_fleetops_platform'])
        self.authenticate(user.login, 'platform-password')
        self.assertIn('/fleet/platform/companies/', self._find('Alpha'))
        self.assertNotIn('Alpha Truck', self._find('Alpha'))
        self.assertEqual(self.url_open('/fleet/bell').status_code, 200)
        self.assertEqual(self.url_open('/fleet/bell/count').json()['total'], 0)

    def test_live_map_has_a_search(self):
        self._login(self.a, 'manager')
        self.assertIn('data-foa-live-find', self.url_open('/fleet/admin/map').text)


@tagged('post_install', '-at_install')
class TestRupee(AdminCase):

    def test_rupee_comes_first(self):
        rupee = self.env.ref('base.NPR')
        self.assertTrue(rupee.format(1500).startswith(rupee.symbol))
        rupee.position = 'after'
        self.env['website']._fleetops_setup_site()
        self.assertEqual(rupee.position, 'after', 'a later choice stays')
