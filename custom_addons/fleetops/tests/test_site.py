import re

from odoo.tests import HttpCase, tagged


@tagged('post_install', '-at_install')
class TestSite(HttpCase):

    def _token(self):
        return re.search(r'name="csrf_token" value="([^"]+)"', self.url_open('/contactus').text).group(1)

    def test_public_pages(self):
        links = set()
        for url in ('/', '/services', '/fleet/pricing', '/about', '/contactus', '/contactus/sent', '/fleet/privacy', '/fleet/terms'):
            page = self.url_open(url)
            self.assertEqual(page.status_code, 200, url)
            self.assertEqual(len(re.findall(r'<h1', page.text)), 1, url)
            links |= set(re.findall(r'href="(/[a-z][^"#?]*)', page.text.split('<body')[-1]))
        for link in sorted(l for l in links if not l.startswith(('/web/', '/fleetops/'))):
            self.assertLess(self.url_open(link).status_code, 400, link)

    def test_contact_form(self):
        Message = self.env['fleetops.message']
        page = self.url_open('/contactus').text
        for name in ('name', 'email', 'company_name', 'topic', 'body'):
            self.assertRegex(page, r'<(input|select|textarea)[^>]* name="%s"' % name)
        self.assertIn('</textarea>', page)
        good = {'name': 'Asha', 'email': 'asha@example.com', 'body': 'Hello <script>', 'topic': 'nonsense', 'csrf_token': self._token()}
        self.assertIn('Please fill in', self.url_open('/contactus', data=dict(good, body='')).text)
        self.assertIn('check the email', self.url_open('/contactus', data=dict(good, email='x')).text)
        self.assertFalse(Message.search([]))
        self.url_open('/contactus', data=dict(good, website='http://spam'))
        self.assertFalse(Message.search([]), 'programs fill in the hidden field')
        self.assertTrue(self.url_open('/contactus', data=good).url.endswith('/contactus/sent'))
        self.assertEqual(Message.search([]).mapped('topic'), ['other'])
        for _i in range(5):
            last = self.url_open('/contactus', data=good)
        self.assertEqual(last.status_code, 429)

    def test_sign_up_button_follows_the_setting(self):
        self.assertIn('Try it free', self.url_open('/').text)
        self.env['ir.config_parameter'].set_param('fleetops.company_signup', 'off')
        self.assertNotIn('Try it free', self.url_open('/').text)
        self.assertEqual(self.url_open('/fleet/pricing').status_code, 200)

    def test_header_switch(self):
        website = self.env['website'].search([], limit=1)
        page = self.url_open('/').text
        self.assertIn('fos-stay', page)
        self.assertNotIn('o_header_standard', page, "Odoo's own effect hides the menu while scrolling")
        website.fleetops_header_stays = False
        self.assertNotIn('fos-stay', self.url_open('/').text)
