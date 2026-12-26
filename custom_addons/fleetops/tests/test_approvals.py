from odoo.exceptions import AccessError
from odoo.tests import tagged

from ..controllers.admin_sections import SECTIONS, SETTINGS
from .test_admin import AdminCase


@tagged('post_install', '-at_install')
class TestApprovals(AdminCase):

    def test_everything_that_waits_is_there(self):
        records = self._records(self.a)
        other = self._records(self.b)
        self._login(self.a, 'manager')
        page = self.url_open('/fleet/admin/approvals').text
        for key in ('requests', 'issues', 'inspections', 'costs'):
            self.assertIn('/fleet/admin/%s/%d' % (key, records[key].id), page)
            self.assertNotIn('/fleet/admin/%s/%d"' % (key, other[key].id), page, 'another company')
        self.assertIn('data-foa-decide', self.url_open('/fleet/admin').text)

    def test_answer_in_place(self):
        cost = self._records(self.a)['costs']
        self._login(self.a, 'manager')
        token = self._token()
        url = '/fleet/admin/costs/%d/do/' % cost.id
        answer = self._post(url + 'approve', {'inline': '1'}, token=token).json()
        self.assertTrue(answer['ok'])
        self.assertEqual(answer['waiting'], 3)
        self.assertEqual(cost.state, 'approved')
        again = self._post(url + 'approve', {'inline': '1'}, token=token).json()
        self.assertFalse(again['ok'], 'somebody else was faster')
        self.assertNotIn('foa-toast-', self.url_open('/fleet/admin/costs').text, 'the message was already shown')

    def test_booking_with_the_suggested_vehicle(self):
        booking = self._records(self.a)['requests']
        self._login(self.a, 'manager')
        page = self.url_open('/fleet/admin/approvals').text
        self.assertIn('name="vehicle" value="%d"' % self.a.vehicle.id, page)
        answer = self._post('/fleet/admin/requests/%d/do/approve' % booking.id,
                            {'inline': '1', 'vehicle': self.a.vehicle.id, 'driver': self.a.driver.id}).json()
        self.assertTrue(answer['ok'], answer)
        self.assertEqual((booking.status, booking.shipment_id.vehicle_id, booking.shipment_id.status), ('approved', self.a.vehicle, 'confirmed'))
        self._post('/fleet/admin/requests/%d/do/approve' % booking.id, {'inline': '1', 'vehicle': self.b.vehicle.id, 'driver': self.b.driver.id})
        self.assertEqual(booking.shipment_id.vehicle_id, self.a.vehicle)


@tagged('post_install', '-at_install')
class TestMarketing(AdminCase):
    """Customers, ratings and totals. No money, no staff, no vehicles, no single shipments."""

    def test_pages(self):
        records = self._records(self.a)
        records['invoices'].write({'rating': 4, 'rating_note': 'Friendly driver'})
        self._login(self.a, 'marketing')
        for url in ('/fleet/admin', '/fleet/admin/help', '/fleet/admin/reports', '/fleet/admin/reports?view=ratings', '/fleet/admin/customers',
                    '/fleet/admin/customers/%d' % self.a.customer.id, '/fleet/admin/customers/new', '/fleet/admin/customer-invites', '/fleet/admin/news', '/fleet/admin/news/new', '/fleet/admin/news/%d' % records['news'].id,
                    '/fleet/admin/keep', '/fleet/admin/reviews', '/fleet/chat', '/my', '/my/security'):
            page = self.url_open(url)
            self.assertEqual(page.status_code, 200, url)
            self.assertNotIn('/fleet/admin/shipments', page.text, url)
        self.assertIn('Friendly driver', self.url_open('/fleet/admin/reports?view=ratings').text)
        for view in ('money', 'drivers', 'fuel', 'deliveries'):
            text = self.url_open('/fleet/admin/reports?view=%s' % view).text
            self.assertNotIn('Income', text, view)
            self.assertNotIn(self.a.driver.name, text, view)
        for key, section in SECTIONS.items():
            if key not in ('customers', 'customer-invites', 'news'):
                for url in ('/fleet/admin/%s' % key, '/fleet/admin/%s/%d' % (key, records[key].id)):
                    self.assertEqual(self.url_open(url).status_code, 404, url)
        for url in ['/fleet/admin/settings/' + page for page in SETTINGS] + ['/fleet/admin/approvals', '/fleet/admin/map', '/fleet/admin/map/data', '/fleet/admin/settings',
                    '/fleet/admin/team-import', '/fleet/billing', '/fleet/platform', '/fleet/admin/shipments/%d/map' % records['shipments'].id]:
            self.assertIn(self.url_open(url).status_code, (403, 404), url)
        cost = records['costs']
        self.assertEqual(self._post('/fleet/admin/costs/%d/do/approve' % cost.id, {'inline': '1'}).status_code, 404)
        self.assertEqual(cost.state, 'submitted')

    def test_other_company(self):
        self._login(self.a, 'marketing')
        self.assertEqual(self.url_open('/fleet/admin/customers/%d' % self.b.customer.id).status_code, 404)
        self.assertNotIn(self.b.customer.name, self.url_open('/fleet/admin/customers').text)

    def test_database_rights(self):
        records = self._records(self.a)
        user = self.a.marketing
        self.assertTrue(records['customers'].with_user(user).name)
        for key in ('shipments', 'requests', 'vehicles', 'drivers', 'costs', 'payments', 'documents', 'maintenance', 'inspections', 'crew', 'team-invites'):
            with self.assertRaises(AccessError, msg=key):
                records[key].with_user(user).read(['id', 'create_date'])
            with self.assertRaises(AccessError, msg=key):
                records[key].with_user(user).check_access('write')
        with self.assertRaises(AccessError):
            records['customers'].with_user(user).unlink()
        with self.assertRaises(AccessError):
            user.with_user(user).fleetops_role = 'owner'

    def test_owner_gives_the_role(self):
        self.a.manager.with_user(self.a.owner).fleetops_role = 'marketing'
        self.assertEqual(self.a.manager._get_fleetops_role(), 'marketing')
        self.assertFalse(self.a.manager.has_group('fleetops.group_fleetops_manager'))
