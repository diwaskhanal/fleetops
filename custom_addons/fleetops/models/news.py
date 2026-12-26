import json
import logging
import urllib.parse
from datetime import timedelta

import requests
from dateutil.relativedelta import relativedelta
from markupsafe import Markup, escape

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools.misc import hash_sign, verify_hash_signed

_logger = logging.getLogger(__name__)

AI_ADDRESS = 'https://api.openai.com/v1/chat/completions'
AI_SECONDS = 25
AI_PER_DAY = 100
QUIET_DAYS = 60
STOP_SCOPE = 'fleetops_no_news'
TEAM = {'everyone': 'Everybody in the team', 'drivers': 'Drivers', 'managers': 'Managers and owners', 'marketing': 'Marketing'}
CUSTOMERS = {'customers': 'All customers', 'customers_quiet': 'Customers who have been quiet for %d days' % QUIET_DAYS, 'customers_new': 'Customers who never ordered'}
TONES = [('friendly', 'Friendly'), ('warm', 'Warm and heartfelt'), ('formal', 'Formal'), ('short', 'Short and clear')]
CHANGES = {'shorter': 'Make it shorter.', 'warmer': 'Make it warmer and more personal.', 'clearer': 'Use simpler words and make the main point clearer.'}


class FleetopsNewsSettings(models.Model):
    _inherit = 'fleetops.proof.config'

    ai_key = fields.Char(string='OpenAI API key', copy=False, groups='fleetops.group_fleetops_owner')
    ai_model = fields.Char(string='AI model', default='gpt-4o-mini')

    def action_test_ai(self):
        self.ensure_one()
        self.check_access('write')
        if not self.env.user.has_group('fleetops.group_fleetops_owner'):
            raise UserError("Only a company owner can test the key.")
        self.env['fleetops.writer']._ask(self.company_id, 'Answer with one word of JSON: {"ok": true}', 'Test')
        return 'The key works. AI can write messages now.'


class FleetopsNewsCustomer(models.Model):
    _inherit = 'fleetops.customer'

    no_news = fields.Boolean(string='Wants no news', help='This customer still gets messages about their own shipments.')

    def _news_groups(self):
        """The customers of one company by how long ago they ordered. Read by the system: the marketing role sees no shipments."""
        today = fields.Datetime.now()
        customers = self.sudo()
        Ship, Ask = self.env['fleetops.shipment'].sudo(), self.env['fleetops.shipment.request'].sudo()
        last = dict(Ship._read_group([('customer_id', 'in', customers.ids), ('status', '!=', 'cancelled')], ['customer_id'], ['scheduled_start:max']))
        asked = dict(Ask._read_group([('customer_id', 'in', customers.ids), ('status', '=', 'submitted')], ['customer_id'], ['create_date:max']))
        groups = {'quiet': [], 'new': [], 'active': []}
        for customer in customers:
            moment = max(filter(None, (last.get(customer), asked.get(customer))), default=None)
            groups['new' if not moment else 'quiet' if moment < today - timedelta(days=QUIET_DAYS) else 'active'].append((customer, moment))
        for rows in groups.values():
            rows.sort(key=lambda r: (r[1] or r[0].create_date, r[0].id))
        return groups

    def _stop_link(self):
        self.ensure_one()
        return '%s/fleet/no-news/%s' % (self.get_base_url(), hash_sign(self.sudo().env, STOP_SCOPE, [self.id, self.email or ''], expiration_hours=24 * 400))

    @api.model
    def _from_stop_link(self, token):
        try:
            data = verify_hash_signed(self.sudo().env, STOP_SCOPE, token)
        except Exception:
            data = None
        customer = self.sudo().browse(data[0]).exists() if data else self.browse()
        return customer if customer and (customer.email or '') == data[1] else self.browse()


class FleetopsNews(models.Model):
    """One message to many people: a greeting for a festival, a change that everybody must know."""
    _name = 'fleetops.news'
    _description = 'Announcement'
    _inherit = ['mail.thread']
    _order = 'id desc'

    name = fields.Char(string='Subject')
    about = fields.Text(string='What is it about?')
    tone = fields.Selection(TONES, default='friendly', required=True)
    language = fields.Char(string='Language', default='English')
    body = fields.Text(string='Message')
    audience = fields.Selection(list(TEAM.items()) + list(CUSTOMERS.items()), string='To', required=True, tracking=True)
    by_chat = fields.Boolean(string='As a message here', default=True)
    by_mail = fields.Boolean(string='As an email')
    send_at = fields.Datetime(string='Send at', tracking=True)
    every_year = fields.Boolean(string='Again every year')
    state = fields.Selection([('draft', 'Draft'), ('planned', 'Planned'), ('sent', 'Sent')], default='draft', required=True, tracking=True, index=True, copy=False)
    sent_at = fields.Datetime(readonly=True, copy=False)
    sent_count = fields.Integer(string='People', readonly=True, copy=False)
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company, index=True)

    @api.constrains('audience')
    def _check_audience(self):
        """Marketing writes to customers. What the team hears comes from managers and owners."""
        user = self.env.user
        if self.env.su or user.has_group('fleetops.group_fleetops_manager'):
            return
        if any(rec.audience not in CUSTOMERS for rec in self):
            raise ValidationError("You can write to customers only.")

    def write(self, vals):
        if not self.env.su and any(rec.state == 'sent' for rec in self) and set(vals) & {'name', 'body', 'audience', 'by_chat', 'by_mail', 'state', 'sent_at', 'sent_count'}:
            raise UserError("This was already sent, so it can no longer be changed.")
        return super().write(vals)

    def _compute_display_name(self):
        for rec in self:
            rec.display_name = rec.name or (rec.about or 'Announcement')[:60]

    # ---------------- to whom ----------------
    def _customers(self):
        found = self.env['fleetops.customer'].sudo().search([('company_id', '=', self.company_id.id)])
        if self.audience != 'customers':
            found = found.browse([c.id for c, _when in found._news_groups()['quiet' if self.audience == 'customers_quiet' else 'new']])
        return found.filtered(lambda c: not c.no_news and (c.user_id or c.email))

    def _team(self):
        return self.env['fleetops.chat']._room(self.company_id, self.audience)._people()

    def _reach(self):
        """(by message here, by email): how many people get it."""
        self.ensure_one()
        if self.audience in TEAM:
            team = self._team()
            return len(team), len(team.filtered(lambda u: u.email or '@' in u.login))
        customers = self._customers()
        return len(customers.filtered('user_id')), len(customers.filtered('email'))

    # ---------------- sending ----------------
    def _check_ready(self):
        self.ensure_one()
        if not (self.name or '').strip() or not (self.body or '').strip():
            raise UserError("Fill in the subject and the message first.")
        if not self.by_chat and not self.by_mail:
            raise UserError("Choose how to send it: as a message here, as an email, or both.")
        if self.by_mail and not self.env['res.users']._fleetops_can_mail():
            raise UserError("This installation cannot send emails yet. Send it as a message here, or add a mail server first.")

    def action_send(self):
        self.ensure_one()
        self.check_access('write')
        self._check_ready()
        if self.state == 'sent':
            raise UserError("This was already sent.")
        here, mails = self._reach()
        if not (here if self.by_chat else 0) + (mails if self.by_mail else 0):
            raise UserError("Nobody would get this. The people you chose have no login and no email address.")
        self._send()
        return 'Sent to %d %s.' % (self.sent_count, 'person' if self.sent_count == 1 else 'people')

    def action_plan(self):
        self.ensure_one()
        self.check_access('write')
        self._check_ready()
        if not self.send_at or self.send_at <= fields.Datetime.now():
            raise UserError("Choose a time in the future under “Send at” and save.")
        self.state = 'planned'
        return 'Planned. It is sent on its own.'

    def action_unplan(self):
        self.ensure_one()
        self.state = 'draft'
        return 'This is a draft again. It is not sent on its own.'

    def _send(self):
        rec = self.sudo()
        writer = rec.create_uid
        reached, mails = set(), []
        if rec.audience in TEAM:
            team = rec._team()
            if rec.by_chat:
                self.env['fleetops.chat']._room(rec.company_id, rec.audience)._say(writer, rec._text('everyone'), news=rec)
                reached |= {('u', u.id) for u in team}
            if rec.by_mail:
                mails = [(('u', u.id), u.email or u.login, u.name, '') for u in team if '@' in (u.email or u.login)]
        else:
            for customer in rec._customers():
                if rec.by_chat and customer.user_id:
                    self.env['fleetops.chat']._for_customer(customer)._say(writer, rec._text(customer.name), news=rec)
                    reached.add(('c', customer.id))
                if rec.by_mail and customer.email:
                    mails.append((('c', customer.id), customer.email, customer.name, customer._stop_link()))
        for _key, address, name, stop in mails:
            body = Markup('<div style="font-size:15px;line-height:1.6">%s</div><p style="color:#635d75">%s</p>') % (
                Markup('<br/>').join(escape(line) for line in rec._text(name).split('\n')), rec.company_id.name)
            if stop:
                body += Markup('<p style="font-size:12px;color:#635d75"><a href="%s">No more news from us, please</a></p>') % stop
            self.env['mail.mail'].sudo().create({'subject': rec.name, 'body_html': body, 'email_to': address, 'auto_delete': True})
        reached |= {m[0] for m in mails}
        rec.write({'state': 'sent', 'sent_at': fields.Datetime.now(), 'sent_count': len(reached)})
        if rec.every_year and rec.send_at:
            again = rec.with_user(writer).sudo().copy({'send_at': rec.send_at + relativedelta(years=1)})
            again.state = 'planned'

    def _text(self, name):
        """{name} becomes the first name of the reader."""
        return self.body.replace('{name}', (name or '').split(' ')[0] or 'there')

    @api.model
    def _cron_send(self):
        for rec in self.sudo().search([('state', '=', 'planned'), ('send_at', '<=', fields.Datetime.now())], limit=50):
            try:
                with self.env.cr.savepoint():
                    rec._check_ready()
                    rec._send()
            except Exception as exc:
                _logger.warning('Announcement %s was not sent: %s', rec.id, exc)
                rec.write({'state': 'draft'})
                rec.message_post(body='This was not sent: %s' % (exc.args[0] if isinstance(exc, UserError) else 'something went wrong. Please try again.'))

    def _whatsapp_link(self):
        self.ensure_one()
        return 'https://wa.me/?' + urllib.parse.urlencode({'text': self._text('')}) if self.body else ''

    # ---------------- written by AI ----------------
    def action_write(self):
        self.ensure_one()
        self.check_access('write')
        self.write(self.env['fleetops.writer']._draft(self.company_id, self.about, self.tone, self.language, self.audience))
        return 'AI wrote a draft. Read it before you send it.'

    def action_change(self, how):
        self.ensure_one()
        self.check_access('write')
        self.write(self.env['fleetops.writer']._change(self.company_id, self.name, self.body, how))
        return 'Changed. Read it before you send it.'


class FleetopsWriter(models.AbstractModel):
    """Asks OpenAI for the words, with the company's own key.

    Only what the person typed, the name of the company and the kind of reader are sent. Never names, addresses or numbers of customers or staff."""
    _name = 'fleetops.writer'
    _description = 'AI Writer'

    @api.model
    def _ready(self, company):
        return bool(self.env['fleetops.proof.config']._for_company(company).ai_key)

    @api.model
    def _ask(self, company, rules, text):
        config = self.env['fleetops.proof.config']._for_company(company)   # read by the system, the key never leaves the server
        if not config.ai_key:
            raise UserError("AI is not switched on. An owner can add an OpenAI key under Settings, AI writing.")
        if not self.env['fleetops.rate.limit'].sudo()._allow('ai_writer', company.id, AI_PER_DAY, 1440):
            raise UserError("AI was used a lot today. Please try again tomorrow.")
        try:
            answer = requests.post(AI_ADDRESS, timeout=AI_SECONDS, headers={'Authorization': 'Bearer %s' % config.ai_key}, json={
                'model': config.ai_model or 'gpt-4o-mini', 'response_format': {'type': 'json_object'},
                'messages': [{'role': 'system', 'content': rules}, {'role': 'user', 'content': text}]})
        except requests.RequestException:
            raise UserError("OpenAI did not answer. Please try again in a moment.")
        if answer.status_code == 401:
            raise UserError("OpenAI does not accept this key. An owner can change it under Settings, AI writing.")
        if answer.status_code == 429:
            raise UserError("OpenAI says the limit or the credit of this key is used up. Check the account at OpenAI.")
        if answer.status_code != 200:
            _logger.warning('OpenAI answered with status %s', answer.status_code)
            raise UserError("OpenAI could not do this (error %d). Check the AI model under Settings, AI writing." % answer.status_code)
        try:
            found = json.loads(answer.json()['choices'][0]['message']['content'])
        except (KeyError, IndexError, TypeError, ValueError):
            found = None
        if not isinstance(found, dict):
            raise UserError("The answer of the AI made no sense. Please try again.")
        return found

    @api.model
    def _clean(self, found):
        subject, body = (found.get(k) if isinstance(found.get(k), str) else '' for k in ('subject', 'message'))
        if not body.strip():
            raise UserError("The AI sent back an empty text. Please try again.")
        return {'name': ' '.join(subject.split())[:120] or 'News', 'body': body.strip()[:1900]}

    @api.model
    def _draft(self, company, about, tone, language, audience):
        about = (about or '').strip()[:1500]
        if not about:
            raise UserError("Say in a few words what the message is about.")
        rules = ('You write short messages for a transport company. Answer as JSON with "subject" (at most 60 characters) and "message" (plain text, at most 120 words, no markdown). '
                 'Start with a greeting that uses {name} exactly like that. End with the name of the company. '
                 'Never invent facts, dates, prices, discounts or promises that are not in the request. Do not add links.')
        text = 'Company: %s\nReaders: %s\nTone: %s\nLanguage: %s\nThe message is about: %s' % (
            company.name, 'our own staff (%s)' % TEAM[audience].lower() if audience in TEAM else 'our customers', dict(TONES).get(tone, 'Friendly'), (language or 'English')[:40], about)
        return self._clean(self._ask(company, rules, text))

    @api.model
    def _change(self, company, subject, body, how):
        if how not in CHANGES or not (body or '').strip():
            raise UserError("There is no message to change yet.")
        rules = ('You improve a message of a transport company. Answer as JSON with "subject" and "message" (plain text). Keep the language, every fact and the word {name} if it is there. '
                 'Add no facts, links or promises. ' + CHANGES[how])
        return self._clean(self._ask(company, rules, 'Subject: %s\n\n%s' % (subject or '', body[:3000])))
