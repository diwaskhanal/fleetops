import re
from datetime import timedelta
from unittest.mock import patch

import requests

from odoo import fields
from odoo.exceptions import AccessDenied, AccessError, UserError
from odoo.tests import HttpCase, tagged
from odoo.tools import mute_logger

from .common import FleetopsCommon

POST = 'odoo.addons.fleetops.models.routing.requests.post'
KATHMANDU, POKHARA, CHITWAN = (27.7172, 85.3240), (28.2096, 83.9856), (27.5291, 84.3542)


class Answer:
    def __init__(self, *metres, status=200):
        self.metres, self.status_code = metres, status

    def raise_for_status(self):
        if self.status_code != 200:
            raise requests.HTTPError('403 for key secret-key')

    def json(self):
        return {'routes': [{'legs': [{'distanceMeters': m} if m else {} for m in self.metres]}]}


@tagged('post_install', '-at_install')
class TestGoogle(FleetopsCommon):

    def setUp(self):
        super().setUp()
        self.config = self.env['fleetops.proof.config']._for_company(self.a.company)
        self.config.write({'google_distances': True, 'google_key': 'secret-key', 'google_daily_limit': 2})
        self.routing = self.env['fleetops.routing']

    def test_distance_comes_from_google(self):
        with patch(POST, return_value=Answer(204300, 0)) as post:
            route = self.routing._route([KATHMANDU, POKHARA, POKHARA], self.a.company)
        self.assertEqual((route['legs'], route['source'], len(route['line'])), ([204.3, 0.0], 'google', 3))
        self.assertEqual(post.call_args.kwargs['headers']['X-Goog-Api-Key'], 'secret-key')
        self.assertNotIn('secret-key', str(route))

    def test_off_by_default_and_only_for_the_own_company(self):
        with patch(POST) as post:
            self.assertEqual(self.routing._route([KATHMANDU, POKHARA], self.b.company)['source'], 'estimate')
            self.assertEqual(self.routing._route([KATHMANDU, POKHARA])['source'], 'estimate')
            self.config.google_distances = False
            self.assertEqual(self.routing._route([KATHMANDU, POKHARA], self.a.company)['source'], 'estimate')
        post.assert_not_called()

    def test_daily_limit(self):
        with patch(POST, return_value=Answer(1000)) as post:
            sources = [self.routing._route([KATHMANDU, POKHARA], self.a.company)['source'] for _i in range(4)]
        self.assertEqual((sources, post.call_count), (['google', 'google', 'estimate', 'estimate'], 2))

    def test_fallback_without_leaking_the_key(self):
        for answer in ({'return_value': Answer(1, status=403)}, {'side_effect': requests.Timeout()}, {'return_value': Answer(1, 2, 3)}):
            self.config.google_daily_limit = 100
            with patch(POST, **answer), self.assertLogs('odoo.addons.fleetops.models.routing', 'WARNING') as log:
                route = self.routing._route([KATHMANDU, POKHARA], self.a.company)
            self.assertEqual(route['source'], 'estimate')
            self.assertNotIn('secret-key', str(log.output))

    @mute_logger('odoo.addons.base.models.ir_model')
    def test_shipment_and_key_rights(self):
        for place, (lat, lng) in ((self.loc_a, KATHMANDU), (self.loc_b, POKHARA)):
            place.write({'lat': lat, 'lng': lng})
        with patch(POST, return_value=Answer(204300)):
            self.a.shipment.with_user(self.a.manager).action_calculate_distances()
        self.assertEqual((self.a.shipment.distance_km, self.a.shipment.route_source), (204.3, 'google'))
        with self.assertRaises(AccessError):
            self.config.with_user(self.a.manager).read(['google_key'])
        with self.assertRaises(AccessError):
            self.config.with_user(self.a.manager).action_test_google()
        with patch(POST, return_value=Answer(14000)):
            self.assertIn('14', self.config.with_user(self.a.owner).action_test_google())
        with patch(POST, return_value=Answer(1, status=403)), self.assertRaises(UserError) as error:
            self.config.with_user(self.a.owner).action_test_google()
        self.assertNotIn('secret-key', str(error.exception))


@tagged('post_install', '-at_install')
class TestConfirmEmail(HttpCase, FleetopsCommon):

    def setUp(self):
        super().setUp()
        self.env['ir.mail_server'].create({'name': 'Test', 'smtp_host': 'mail.invalid'})
        self.sent = []
        Mail = type(self.env['mail.mail'])
        self.patch(Mail, 'send', lambda mails, **kw: self.sent.extend(mails.mapped(lambda m: (m.email_to, m.body_html))))

    def _token(self, url):
        return re.search(r'name="csrf_token" value="([^"]+)"', self.url_open(url).text).group(1)

    def _sign_up(self):
        self.authenticate(None, None)
        page = self.url_open('/fleet/signup/submit', data={
            'company_name': 'Gamma Freight', 'owner_name': 'Gita', 'email': 'gita@example.com', 'password': 'long-enough', 'password_confirm': 'long-enough',
            'terms': '1', 'csrf_token': self._token('/fleet/signup')})
        return page, self.env['res.users'].search([('login', '=', 'gita@example.com')])

    def _path(self, body):
        return re.search(r'(/fleet/confirm/[^"]+)"', body).group(1)

    def _can_sign_in(self, password='long-enough'):
        self.authenticate(None, None)
        page = self.url_open('/web/login', data={'csrf_token': self._token('/web/login'), 'login': 'gita@example.com', 'password': password})
        return page

    def test_confirm_before_the_first_sign_in(self):
        page, user = self._sign_up()
        self.assertTrue(page.url.endswith('/fleet/confirm'))
        self.assertIn('gita@example.com', page.text)
        self.assertTrue(user.fleetops_email_pending)
        self.assertIn('confirm your email address first', self._can_sign_in().text)
        self.assertNotIn('confirm your email address first', self._can_sign_in('wrong-password').text)
        link = self._path(self.sent[0][1])
        self.assertIn('Yes, confirm my email', self.url_open(link).text)
        self.assertTrue(user.fleetops_email_pending, 'opening the link alone changes nothing')
        self.assertIn('is confirmed', self.url_open(link, data={'csrf_token': self._token(link)}).text)
        self.assertFalse(user.fleetops_email_pending)
        self.assertIn('/fleet/admin', self._can_sign_in().url)

    def test_bad_links(self):
        _page, user = self._sign_up()
        link = self._path(self.sent[0][1])
        for bad in ('/fleet/confirm/x', '/fleet/confirm/%C3%A9', link[:-4] + 'AAAA'):
            self.assertIn('no longer works', self.url_open(bad).text, bad)
        with patch('odoo.tools.misc.datetime.datetime') as clock:
            clock.now.return_value = fields.Datetime.now() + timedelta(hours=60)
            self.assertFalse(self.env['res.users']._fleetops_user_from_link(link.rsplit('/', 1)[1]))
        user.login = 'other@example.com'
        self.assertIn('no longer works', self.url_open(link).text)
        self.assertTrue(user.fleetops_email_pending)

    def test_new_link(self):
        self._sign_up()
        token = self._token('/fleet/confirm')
        answers = [re.sub(r'\S+@example.com|value="[^"]*"', '', self.url_open('/fleet/confirm/again', data={'csrf_token': token, 'email': mail}).text)
                   for mail in ('gita@example.com', 'nobody@example.com', 'alpha_owner@example.com')]
        self.assertEqual([m for m, _b in self.sent], ['gita@example.com'] * 2)
        said = [re.search(r'role="status">(.*?)</p>', a, re.S).group(1).replace('<strong></strong>', '') for a in answers]
        self.assertEqual(said[0], said[1], 'the answer does not tell who has an account')
        for _i in range(5):
            self.url_open('/fleet/confirm/again', data={'csrf_token': token, 'email': 'gita@example.com'})
        self.assertLessEqual(len(self.sent), 5, 'nobody can flood a mailbox')

    def test_without_mail_server_and_when_switched_off(self):
        self.env['ir.config_parameter'].set_param('fleetops.confirm_email', 'off')
        page, user = self._sign_up()
        self.assertIn('/web/login', page.url)
        self.assertFalse(user.fleetops_email_pending)
        self.env['ir.config_parameter'].set_param('fleetops.confirm_email', 'on')
        self.assertTrue(self.env['res.users']._fleetops_confirm_needed())
        self.env['ir.mail_server'].search([]).active = False
        self.assertFalse(self.env['res.users']._fleetops_confirm_needed())

    def test_password_link_confirms_and_nobody_can_confirm_themselves(self):
        _page, user = self._sign_up()
        with self.assertRaises(AccessError):
            user.with_user(user).write({'fleetops_email_pending': False})
        with self.assertRaises(AccessDenied):
            user.with_user(user)._check_credentials({'type': 'password', 'password': 'long-enough'}, {'interactive': True})
        user.partner_id.signup_prepare()
        token = user.partner_id._generate_signup_token()
        self.env['res.users'].sudo().signup({'password': 'another-long-one'}, token)
        self.assertFalse(user.fleetops_email_pending)
