import re

from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from ..controllers.admin_sections import SECTIONS, SWITCH_OF
from ..models.role import NEEDS
from .test_admin import AdminCase


@tagged('post_install', '-at_install')
class TestOwnRoles(AdminCase):
    maxDiff = None

    def _role(self, *on, **more):
        return self.env['fleetops.role'].create(dict({'name': 'Engineer', 'company_id': self.a.company.id}, **{'can_' + k: True for k in on}, **more))

    def _engineer(self, *on):
        """The marketing person of company A gets the new role."""
        role = self._role(*on)
        self.a.marketing.with_user(self.a.owner).with_company(self.a.company).fleetops_role = 'role_%d' % role.id
        self.authenticate(self.a.marketing.login, '%s-password' % self.a.marketing.name)
        return role

    def test_only_owners_make_roles(self):
        self._login(self.a, 'owner')
        token = self._token('/fleet/admin/roles/new')
        self._post('/fleet/admin/roles/new', {'name': 'Engineer', 'can_vehicles_edit': '1'}, token=token)
        role = self.env['fleetops.role'].search([('name', '=', 'Engineer')])
        self.assertEqual((role.company_id, role.can_vehicles, role.can_trips), (self.a.company, True, False), 'changing needs seeing')
        page = self.url_open('/fleet/admin/team/%d' % self.a.marketing.id).text
        self.assertIn('role_%d' % role.id, page)
        self._login(self.b, 'owner')
        self.assertEqual(self.url_open('/fleet/admin/roles/%d' % role.id).status_code, 404)
        self.assertNotIn('role_%d' % role.id, self.url_open('/fleet/admin/team/%d' % self.b.manager.id).text)
        with self.assertRaises(UserError):
            self.b.manager.sudo().fleetops_role = 'role_%d' % role.id
        for who in ('manager', 'marketing', 'driver'):
            self._login(self.a, who)
            self.assertNotIn('can_trips', self.url_open('/fleet/admin/roles/new').text, who)
            with self.assertRaises(AccessError):
                role.with_user(getattr(self.a, 'driver_user' if who == 'driver' else who)).write({'can_money': True})

    def test_nothing_is_open_at_first(self):
        self._engineer()
        self.assertEqual(self.url_open('/fleet/admin').status_code, 200)
        self.assertEqual(self.url_open('/fleet/chat').status_code, 200)
        self._closed(set(SECTIONS))
        for url in ('approvals', 'map', 'map/data', 'reviews', 'keep', 'reports', 'settings/prices', 'team-import', 'shipments/free'):
            self.assertEqual(self.url_open('/fleet/admin/' + url).status_code, 404, url)
        user = self.a.marketing
        for model in [m for m in self.env if m.startswith('fleetops.') and m not in ('fleetops.location',) and not self.env[m]._abstract]:
            self.assertFalse(self.env[model].with_user(user).has_access('read'), model)

    def _closed(self, keys):
        for key in keys:
            for url in ('/fleet/admin/%s' % key, '/fleet/admin/%s/new' % key, '/fleet/admin/%s/1' % key):
                self.assertEqual(self.url_open(url).status_code, 404, url)

    def test_every_switch_opens_its_pages_and_no_others(self):
        records = self._records(self.a)
        role, bad = self._engineer(), []

        def expect(url, code, source=''):
            page = self.url_open(url)
            if page.status_code != code:
                bad.append((key, url, page.status_code, source))
            elif code == 200 and not source:
                links.update({link.replace('&amp;', '&'): url for link in re.findall(r'href="(/fleet/[^"#]*)"', page.text)})
            return page
        for key in NEEDS:
            role.write({'can_' + k: False for k in NEEDS})
            role.write({'can_' + key: True})
            on, links = role._switched_on(), {}
            home = self.url_open('/fleet/admin')
            self.assertEqual(home.status_code, 200, key)
            for url in sorted(set(re.findall(r'href="(/fleet/(?:admin|chat)[^"#]*)"', home.text))):
                expect(url.replace('&amp;', '&'), 200)
            mine = {s for s in SWITCH_OF if on & set(SECTIONS[s].needs)}
            self._closed(set(SECTIONS) - mine)
            for name in mine:
                section = SECTIONS[name]
                base = '/fleet/admin/' + name
                for query in ('?view=list', '?view=list&q=a', '?csv=1'):
                    expect(base + query, 200)
                rec = self.env[section.model].with_user(self.a.marketing).search(section.domain(self.env(user=self.a.marketing)), limit=1)
                if rec:
                    page = expect('%s/%d' % (base, rec.id), 200)
                    if section.change not in on:
                        bad += [(key, name, 'button', b) for b in re.findall(r'/do/\w+', page.text) if (b, key) != ('/do/pay', 'money_edit')]
                        bad += [(key, name, 'save')] if 'class="btn btn-primary">Save' in page.text else []
                may = section.create and section.form and section.change in on
                expect(base + '/new', 200 if may else 404)
            for url in ('/fleet/search?q=a', '/fleet/bell', '/fleet/bell/count', '/my', '/fleet/help'):
                expect(url, 200)
            for url, source in links.items():
                if url not in ('/fleet/leave',) and 'csv=1' not in url:
                    expect(url, 200, source)
        self.assertTrue(records)
        self.assertEqual('\n'.join(map(str, bad)), '')

    def test_work_with_a_role(self):
        role = self._engineer('trips_edit', 'vehicles_edit')
        user = self.a.marketing
        self._post('/fleet/admin/vehicles/new', {'name': 'New van', 'license_plate': 'E-1', 'vehicle_type': 'van'}, token=self._token('/fleet/admin/vehicles/new'))
        self.assertTrue(self.env['fleetops.vehicle'].search([('license_plate', '=', 'E-1'), ('company_id', '=', self.a.company.id)]))
        ship = self.a.shipment
        self._post('/fleet/admin/shipments/%d/do/confirm' % ship.id, token=self._token('/fleet/admin/vehicles/new'))
        self.assertEqual(ship.status, 'confirmed')
        before = len(ship.payment_ids)
        self._post('/fleet/admin/shipments/%d/do/pay' % ship.id, {'amount': '5', 'method': 'cash', 'date': '2026-01-01'}, token=self._token('/fleet/admin/vehicles/new'))
        self.assertEqual(len(ship.payment_ids), before, 'money is off')
        with self.assertRaises(AccessError):
            self.env['fleetops.vehicle'].with_user(user).browse(self.b.vehicle.id).name   # another company
        role.with_user(self.a.owner).write({'can_vehicles': False, 'can_vehicles_edit': False})
        self.assertEqual(self.url_open('/fleet/admin/vehicles').status_code, 404, 'a change counts at once')

    def test_approve_and_decide(self):
        start = self.a.shipment.scheduled_start.replace(year=2031)
        booking = self.env['fleetops.shipment.request'].create({
            'customer_id': self.a.customer.id, 'company_id': self.a.company.id, 'vehicle_type': 'truck', 'origin_id': self.loc_a.id, 'destination_id': self.loc_b.id,
            'weight': 10, 'distance_km': 5, 'scheduled_start': start, 'expected_delivery': start.replace(hour=23, minute=59, second=59)})
        self._engineer('trips_edit')
        page = self.url_open('/fleet/admin/approvals').text
        self.assertIn(booking.name if booking.name in page else 'requests/%d' % booking.id, page)
        self._post('/fleet/admin/requests/%d/do/approve' % booking.id, {'vehicle': self.a.vehicle.id, 'driver': self.a.driver.id}, token=self._token('/fleet/admin/requests/new'))
        self.assertEqual((booking.status, booking.shipment_id.status), ('approved', 'confirmed'))

    def test_role_in_an_invitation(self):
        role = self._role('people')
        invite = self.env['fleetops.team.invitation'].create({'email': 'eva@example.com', 'fleetops_role': 'role_%d' % role.id, 'company_id': self.a.company.id})
        with self.assertRaises(UserError):
            role.unlink()
        self.authenticate(None, None)
        url = '/fleet/team/join/%s' % invite.token
        page = self.url_open(url).text
        self.assertIn('Engineer', page)
        token = re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)
        self.url_open(url + '/submit', data={'csrf_token': token, 'name': 'Eva', 'password': 'long-enough', 'password_confirm': 'long-enough', 'terms': '1'})
        eva = self.env['res.users'].search([('login', '=', 'eva@example.com')])
        self.assertEqual(eva._get_fleetops_role(), 'role_%d' % role.id)
        self.assertTrue(eva._fleetops_can('people'))
        self.assertFalse(eva._fleetops_can('people_edit'))
        eva.fleetops_role = 'driver'
        self.assertFalse(eva._fleetops_can('people'), 'another role takes the old rights away')
        invite.unlink()
        role.unlink()

    def test_names_of_roles(self):
        with self.assertRaises(UserError):
            self._role(name='Fleet Manager')
