import json
from datetime import timedelta
from unittest.mock import Mock, patch

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged
from odoo.tools import mute_logger

from .test_admin import AdminCase

POST = 'odoo.addons.fleetops.models.news.requests.post'


def answer(status=200, **content):
    return Mock(status_code=status, json=lambda: {'choices': [{'message': {'content': json.dumps(content)}}]})


@tagged('post_install', '-at_install')
class TestBoards(AdminCase):

    def test_board_and_list(self):
        self.a.shipment.action_confirm()
        self._login(self.a, 'manager')
        url = '/fleet/admin/shipments'
        self.assertNotIn('data-foa-lane', self.url_open(url).text)
        page = self.url_open(url + '?view=board').text
        self.assertIn('data-foa-lane', page)
        self.assertIn(self.a.shipment.name, page)
        self.assertNotIn(self.b.shipment.name, page)
        self.assertIn('data-foa-lane', self.url_open(url).text, 'the choice is remembered')
        self.assertNotIn('data-foa-lane', self.url_open(url + '?view=list').text)
        for key in ('requests', 'maintenance', 'news'):
            self.assertIn('data-foa-lane', self.url_open('/fleet/admin/%s?view=board' % key).text, key)

    def test_tasks_are_for_owners(self):
        task = self.env['fleetops.task'].create({'name': 'Open a depot in Pokhara', 'company_id': self.a.company.id})
        for who in ('manager', 'marketing', 'driver', 'customer'):
            self._login(self.a, who)
            for url in ('/fleet/admin/tasks', '/fleet/admin/tasks/%d' % task.id):
                self.assertNotIn('Pokhara', self.url_open(url).text, (who, url))
            with self.assertRaises(AccessError):
                task.with_user(self.a.portal if who == 'customer' else self.a.driver_user if who == 'driver' else getattr(self.a, who)).read(['name'])
        self._login(self.b, 'owner')
        self.assertEqual(self.url_open('/fleet/admin/tasks/%d' % task.id).status_code, 404)
        self._login(self.a, 'owner')
        self.assertIn('Pokhara', self.url_open('/fleet/admin/tasks').text)
        self.assertTrue(self._post('/fleet/admin/tasks/%d/do/to_doing' % task.id, {'inline': '1'}).json()['ok'])
        self.assertEqual(task.state, 'doing')
        self._post('/fleet/admin/tasks/new', {'name': 'Buy a truck', 'state': 'waiting', 'area': 'other'})
        self.assertEqual(self.env['fleetops.task'].search([('name', '=', 'Buy a truck')]).company_id, self.a.company)


@tagged('post_install', '-at_install')
class TestChat(AdminCase):

    def _room(self, key, data=None):
        return self.env['fleetops.chat']._room((data or self.a).company, key)

    def test_only_the_right_people_see_a_room(self):
        people = {'owner': self.a.owner, 'manager': self.a.manager, 'marketing': self.a.marketing, 'driver': self.a.driver_user}
        may = {'everyone': set(people), 'drivers': {'driver'}, 'managers': {'owner', 'manager'}, 'marketing': {'marketing'}}
        for key, allowed in may.items():
            room = self._room(key)
            writer = people[sorted(allowed)[0]]
            room._say(writer, 'Secret of ' + key)
            self.assertEqual(set(room._people().ids), {people[w].id for w in allowed}, key)
        self.assertNotIn(self.b.owner, self._room('everyone')._people())
        for who in list(people) + ['customer']:
            self._login(self.a, who)
            token = self._token('/fleet/chat') if who != 'customer' else None
            for key, allowed in may.items():
                room = self._room(key)
                for url in ('/fleet/chat/%d' % room.id, '/fleet/chat/%d/lines?after=0' % room.id):
                    page = self.url_open(url)
                    self.assertEqual(page.status_code, 200 if who in allowed else 404, (who, url))
                    self.assertEqual('Secret of ' + key in page.text, who in allowed, (who, url))
                if token and who not in allowed:
                    self.assertEqual(self._post('/fleet/chat/%d/send' % room.id, {'text': 'Hi', 'inline': '1'}, token=token).status_code, 404)
                    with self.assertRaises(AccessError):
                        room._say(people[who], 'Hi')
        self._login(self.b, 'owner')
        self.assertEqual(self.url_open('/fleet/chat/%d' % self._room('everyone').id).status_code, 404)
        self.assertNotIn('Secret of', self.url_open('/fleet/chat').text)

    def test_nobody_reads_the_tables(self):
        self._room('drivers')._say(self.a.driver_user, 'Hello')
        for user in (self.a.owner, self.a.manager, self.a.driver_user, self.a.portal):
            for model in ('fleetops.chat', 'fleetops.chat.line', 'fleetops.chat.seen'):
                with self.assertRaises(AccessError):
                    self.env[model].with_user(user).search([])

    def test_send_count_and_read(self):
        room = self._room('everyone')
        self._login(self.a, 'driver')
        sent = self._post('/fleet/chat/%d/send' % room.id, {'text': '<b>Tyre</b> is flat', 'inline': '1'}, token=self._token('/fleet/chat/%d' % room.id)).json()
        self.assertFalse(sent['error'])
        self.assertTrue(sent['line']['mine'])
        self.assertEqual(self.url_open('/fleet/chat/unread').json()['total'], 0, 'your own message is not new')
        self._login(self.a, 'manager')
        self.assertEqual(self.url_open('/fleet/chat/unread').json(), {'total': 1, 'chats': {str(room.id): 1}})
        page = self.url_open('/fleet/chat/%d' % room.id).text
        self.assertIn('&lt;b&gt;Tyre', page)
        self.assertNotIn('<b>Tyre', page)
        self.assertEqual(self.url_open('/fleet/chat/unread').json()['total'], 0)
        for text in ('   ', 'x' * 2001):
            self.assertTrue(self._post('/fleet/chat/%d/send' % room.id, {'text': text, 'inline': '1'}, token=self._token('/fleet/chat/%d' % room.id)).json()['error'])

    def test_groups_and_two_people(self):
        Chat = self.env['fleetops.chat']
        two = Chat._start(self.a.manager, self.a.driver_user)
        self.assertEqual((two.kind, Chat._start(self.a.driver_user, self.a.manager)), ('direct', two), 'the same two people have one conversation')
        self.assertFalse(Chat._open(self.a.owner, two.id), 'not even the owner reads along')
        with self.assertRaises(UserError):
            Chat._start(self.a.manager, self.b.manager)
        with self.assertRaises(UserError):
            Chat._start(self.a.portal, self.a.manager)
        self._login(self.a, 'manager')
        self._post('/fleet/chat/new', {'people': [str(self.a.owner.id), str(self.a.marketing.id), str(self.b.owner.id)], 'name': 'Dashain sale'}, token=self._token('/fleet/chat'))
        group = Chat.search([('name', '=', 'Dashain sale')])
        self.assertEqual(group.user_ids, self.a.owner | self.a.marketing | self.a.manager)

    def test_customer_and_office(self):
        self._login(self.a, 'customer')
        self.assertIn(self.a.company.name, self.url_open('/fleet/chat').text)
        chat = self.env['fleetops.chat'].search([('customer_id', '=', self.a.customer.id)])
        self._post('/fleet/chat/%d/send' % chat.id, {'text': 'Where is my box?'}, token=self._token('/fleet/chat'))
        self.assertEqual(self.url_open('/fleet/admin/news').status_code == 200 and 'foa-save' in self.url_open('/fleet/admin/news').text, False)
        self._login(self.a, 'manager')
        self.assertIn('Where is my box?', self.url_open('/fleet/chat/%d' % chat.id).text)
        chat._say(self.a.manager, 'It arrives at five.')
        for who in ('driver', 'marketing'):
            self._login(self.a, who)
            self.assertEqual(self.url_open('/fleet/chat/%d' % chat.id).status_code, 404, who)
        self._login(self.b, 'customer')
        self.assertEqual(self.url_open('/fleet/chat/%d' % chat.id).status_code, 404)
        self._login(self.a, 'customer')
        page = self.url_open('/fleet/chat').text
        self.assertIn('It arrives at five.', page)
        self.assertNotIn(self.a.manager.name, page, 'the customer talks to the company, not to a name')
        self.assertTrue(self.a.customer._personal_data()['messages'])
        self.a.shipment.status = 'cancelled'
        self.a.customer.with_user(self.a.owner).action_erase_personal_data()
        self.assertFalse(chat.exists())


@tagged('post_install', '-at_install')
class TestNews(AdminCase):

    def _news(self, user=None, **vals):
        user = user or self.a.manager
        return self.env['fleetops.news'].with_user(user).create(dict({'name': 'Happy Dashain', 'body': 'Dear {name}, enjoy the holidays.', 'audience': 'customers', 'company_id': self.a.company.id}, **vals))

    def _config(self, **vals):
        config = self.env['fleetops.proof.config'].sudo()._for_company(self.a.company)
        config.write(vals)
        return config

    def test_send_to_customers(self):
        mail = self.env['mail.mail'].sudo()
        old = mail.search([])
        news = self._news(by_mail=True)
        with patch.object(type(self.env['res.users']), '_fleetops_can_mail', return_value=True):
            news.action_send()
        self.assertEqual((news.state, news.sent_count), ('sent', 1))
        chat = self.env['fleetops.chat'].search([('customer_id', '=', self.a.customer.id)])
        self.assertEqual(chat.line_ids.body, 'Dear Alpha, enjoy the holidays.')
        sent = mail.search([]) - old
        self.assertEqual(sent.mapped('email_to'), [self.a.customer.email])
        self.assertIn('/fleet/no-news/', sent.body_html)
        self.assertFalse(self.env['fleetops.chat.line'].sudo().search([('chat_id.company_id', '=', self.b.company.id)]))
        with self.assertRaises(UserError):
            news.action_send()
        with self.assertRaises(UserError):
            news.with_user(self.a.manager).body = 'Changed later'

    def test_no_more_news(self):
        link = self.a.customer._stop_link().split('/fleet/', 1)[1]
        self.authenticate(None, None)
        page = self.url_open('/fleet/' + link)
        self.assertFalse(self.a.customer.no_news, 'mail programs open links on their own')
        token = self._csrf(page.text)
        self.url_open('/fleet/' + link, data={'csrf_token': token})
        self.assertTrue(self.a.customer.no_news)
        self.assertIn('does not work', self.url_open('/fleet/no-news/wrong').text)
        with self.assertRaises(UserError):
            self._news().action_send()

    def _csrf(self, text):
        return text.split('name="csrf_token" value="')[1].split('"')[0]

    def test_team_room_and_planning(self):
        news = self._news(audience='drivers', every_year=True, send_at=fields.Datetime.now() + timedelta(days=1))
        news.action_plan()
        News = self.env['fleetops.news'].sudo()
        News._cron_send()
        self.assertEqual(news.state, 'planned', 'not yet')
        news.sudo().send_at = fields.Datetime.now() - timedelta(minutes=1)
        News._cron_send()
        self.assertEqual(news.state, 'sent')
        self.assertIn('enjoy the holidays', self.env['fleetops.chat']._room(self.a.company, 'drivers').line_ids.body)
        again = News.search([('company_id', '=', self.a.company.id), ('state', '=', 'planned')])
        self.assertEqual(len(again), 1)
        self.assertGreater(again.send_at, fields.Datetime.now() + timedelta(days=300))
        with self.assertRaises(UserError):
            self._news(send_at=fields.Datetime.now() - timedelta(days=1)).action_plan()

    def test_marketing_writes_to_customers_only(self):
        self._news(self.a.marketing)
        with self.assertRaises(UserError):
            self._news(self.a.marketing, audience='drivers')
        staff = self._news(audience='managers', name='Quota of the month')
        self._login(self.a, 'marketing')
        self.assertEqual(self.url_open('/fleet/admin/news/%d' % staff.id).status_code, 404)
        self.assertNotIn('Quota of the month', self.url_open('/fleet/admin/news').text)
        self.assertNotIn('value="drivers"', self.url_open('/fleet/admin/news/new').text)
        self._post('/fleet/admin/news/new', {'name': 'Hi', 'body': 'Hi', 'audience': 'everyone', 'tone': 'friendly'}, token=self._token('/fleet/admin/news/new'))
        self.assertFalse(self.env['fleetops.news'].search([('name', '=', 'Hi')]))
        self._login(self.b, 'manager')
        self.assertEqual(self.url_open('/fleet/admin/news/%d' % staff.id).status_code, 404)

    def test_ai_writes_a_draft(self):
        self._config(ai_key='sk-test-secret')
        self._login(self.a, 'manager')
        with patch(POST, return_value=answer(subject='More loads', message='Hi {name}, we go for it.')) as call:
            self._post('/fleet/admin/news/new', {'about': 'More loads this month', 'audience': 'drivers', 'tone': 'warm', 'language': 'English', 'by_chat': '1'})
        news = self.env['fleetops.news'].search([('about', '=', 'More loads this month')])
        self.assertEqual((news.name, news.body, news.state), ('More loads', 'Hi {name}, we go for it.', 'draft'), 'AI never sends anything')
        said = json.dumps(call.call_args.kwargs['json'])
        for private in (self.a.customer.name, self.a.driver.name, self.a.customer.phone, self.a.manager.login, 'sk-test-secret'):
            self.assertNotIn(private, said)
        page = self.url_open('/fleet/admin/news/%d' % news.id).text
        self.assertNotIn('sk-test-secret', page)
        with patch(POST, return_value=answer(subject='More', message='Go!')):
            news.with_user(self.a.manager).action_change('shorter')
        self.assertEqual(news.body, 'Go!')

    @mute_logger('odoo.addons.fleetops.models.news')
    def test_ai_goes_wrong(self):
        news = self._news(about='A party')
        with self.assertRaises(UserError):
            news.action_write()
        self._config(ai_key='sk-test-secret')
        for wrong in (answer(401), answer(429), answer(500), answer(subject='x'), Mock(status_code=200, json=lambda: {'nothing': 1}), Mock(status_code=200, json=lambda: {'choices': [{'message': {'content': '[1]'}}]})):
            with patch(POST, return_value=wrong), self.assertRaises(UserError):
                news.action_write()
        self.assertEqual(news.body, 'Dear {name}, enjoy the holidays.')
        with patch('odoo.addons.fleetops.models.news.AI_PER_DAY', 0), patch(POST) as call, self.assertRaises(UserError):
            news.action_write()
        call.assert_not_called()

    def test_only_owners_see_the_key(self):
        config = self._config(ai_key='sk-test-secret')
        with self.assertRaises(AccessError):
            config.with_user(self.a.manager).read(['ai_key'])
        self._login(self.a, 'manager')
        self.assertEqual(self.url_open('/fleet/admin/settings/ai').status_code, 404)
        self._login(self.a, 'owner')
        self.assertNotIn('sk-test-secret', self.url_open('/fleet/admin/settings/ai').text)

    def test_groups_of_customers(self):
        self.assertEqual([len(self.a.customer._news_groups()[k]) for k in ('quiet', 'new', 'active')], [0, 0, 1])
        start = fields.Datetime.now() - timedelta(days=90)
        self.a.shipment.write({'scheduled_start': start, 'expected_delivery': start + timedelta(days=1)})
        self.assertEqual(len(self.a.customer._news_groups()['quiet']), 1)
        self.assertEqual(self._news(audience='customers_quiet')._reach(), (1, 1))
        self.a.shipment.unlink()
        self.assertEqual(self._news(audience='customers_new')._reach(), (1, 1))


@tagged('post_install', '-at_install')
class TestSameFrame(AdminCase):

    def test_everybody_has_the_left_panel(self):
        for who, urls in (('driver', {'/fleet/driver': 'My trips', '/fleet/driver/history': 'History', '/fleet/driver/costs': 'Costs', '/my/security': '', '/fleet/chat': 'Messages', '/fleet/help': 'Help'}),
                          ('customer', {'/fleet/my': 'Overview', '/fleet/my/requests': 'My bookings', '/fleet/my/requests/new': 'New booking', '/fleet/my/account': '', '/fleet/chat': 'Messages', '/fleet/help': 'Help'})):
            self._login(self.a, who)
            for url, title in urls.items():
                page = self.url_open(url)
                self.assertEqual(page.status_code, 200, url)
                self.assertIn('foa-side', page.text, url)
                self.assertEqual(page.text.count('<h1'), 1, url)
                shown = page.text.split('<title>')[1].split('</title>')[0].strip()
                self.assertIn(title, shown, url)
                self.assertNotRegex(shown, r'Driver -|portal_|Fleet', url)
