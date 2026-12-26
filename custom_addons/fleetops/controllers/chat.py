from werkzeug.exceptions import NotFound

from odoo import fields, http
from odoo.exceptions import AccessError, UserError
from odoo.http import request
from odoo.tools import format_date, format_datetime

from .admin_engine import picture, user_zone

SHOWN = 60


class FleetopsChatPages(http.Controller):
    """Messages between people of one company, and between a customer and the office."""

    def _chats(self):
        """The model as the system. Every method that is used here checks the person first."""
        user = request.env.user
        role = user._get_fleetops_role()
        known = role in ('owner', 'manager', 'marketing', 'driver') or (
            role == 'customer' and request.env['fleetops.customer'].sudo().search_count([('user_id', '=', user.id)], limit=1))
        if not known:
            raise NotFound()
        return request.env['fleetops.chat'].sudo()

    def _chat(self, chat_id):
        chat = self._chats()._open(request.env.user, chat_id)
        if not chat:
            raise NotFound()
        return chat

    def _line(self, line):
        env, user = request.env, request.env.user
        moment = fields.Datetime.context_timestamp(line.with_context(tz=user_zone()), line.create_date)
        customer = line.chat_id.kind == 'customer'
        office = customer and line.author_id != line.chat_id.customer_id.user_id
        name = line.chat_id.company_id.name if office and user.share else line.author_id.name or 'Somebody who left'
        return {'id': line.id, 'mine': line.author_id == user, 'name': name, 'pic': picture(line.author_id or user) if not (office and user.share) else picture(line.chat_id.company_id),
                'text': line.body, 'news': bool(line.news_id), 'day': format_date(env, moment.date(), date_format='EEEE, d MMMM'),
                'time': format_datetime(env, line.create_date, tz=user_zone(), dt_format='h:mm a')}

    def _rows(self, chats, unread):
        user = request.env.user
        today = fields.Date.context_today(user)
        rows = []
        for chat in chats:
            last = chat.last_line_id
            when = fields.Datetime.context_timestamp(chat.with_context(tz=user_zone()), chat.last_at) if last else None
            who = 'You: ' if last.author_id == user else '%s: ' % last.author_id.name.split()[0] if last and chat.kind in ('room', 'group') and last.author_id else ''
            rows.append({'id': chat.id, 'title': chat._title(user), 'pic': self._face(chat), 'icon': {'room': 'fa-users', 'group': 'fa-users'}.get(chat.kind), 'last': who + last.body[:80] if last else chat._note(user),
                         'when': '' if not when else when.strftime('%H:%M') if when.date() == today else format_date(request.env, when.date(), date_format='d MMM'), 'unread': unread.get(chat.id, 0)})
        return rows

    def _face(self, chat):
        user = request.env.user
        if chat.kind == 'direct':
            return picture((chat.user_ids - user)[:1] or user)
        if chat.kind == 'customer':
            return picture(chat.company_id if chat.customer_id.user_id == user else chat.customer_id)
        return {}

    @http.route(['/fleet/chat', '/fleet/chat/<int:chat_id>'], type='http', auth='user', website=True, methods=['GET'], sitemap=False)
    def page(self, chat_id=None, **kw):
        user, Chats = request.env.user, self._chats()
        chats = Chats._mine(user)
        # rooms first while nothing was written, then the newest conversation on top
        chats = chats.sorted(lambda c: (c.last_at or c.create_date).timestamp() if c.last_line_id else -c.id, reverse=True)
        chat = self._chat(chat_id) if chat_id else (chats if user.share else Chats.browse())
        if chat:
            chat._seen(user)
            chats |= chat
        lines = request.env['fleetops.chat.line'].sudo().search([('chat_id', '=', chat.id)], order='id desc', limit=SHOWN).sorted('id') if chat else []
        phone = ''
        if chat.kind == 'direct':
            phone = request.env['fleetops.driver'].sudo().search([('user_id', 'in', (chat.user_ids - user).ids), ('user_id', '!=', False)], limit=1).phone
        elif chat.kind == 'customer' and not user.share:
            phone = chat.customer_id.phone
        elif chat.kind == 'customer':
            phone = chat.company_id.phone
        note = request.session.pop('fleet_note', None)
        return request.render('fleetops.chat_page', {
            'chat': chat, 'rows': self._rows(chats, Chats._unread(user, chats)), 'lines': [self._line(line) for line in lines], 'phone': phone, 'chat_title': chat._title(user) if chat else '',
            'chat_note': chat._note(user) if chat else '', 'chat_error': note[1] if note else None, 'people': [] if user.share else [
                {'id': p.id, 'name': p.name, 'role': dict(p._fields['fleetops_role']._description_selection(request.env)).get(p._get_fleetops_role(), ''), 'pic': picture(p)} for p in Chats._colleagues(user)]})

    @http.route('/fleet/chat/<int:chat_id>/lines', type='http', auth='user', website=True, methods=['GET'], sitemap=False)
    def lines(self, chat_id, after='0', **kw):
        chat = self._chat(chat_id)
        lines = request.env['fleetops.chat.line'].sudo().search([('chat_id', '=', chat.id), ('id', '>', int(after) if after.isdigit() else 0)], limit=200)
        if lines:
            chat._seen(request.env.user)
        return request.make_json_response([self._line(line) for line in lines], headers=[('Cache-Control', 'no-store')])

    @http.route('/fleet/chat/<int:chat_id>/send', type='http', auth='user', website=True, methods=['POST'], csrf=True)
    def send(self, chat_id, text='', inline=None, **post):
        chat, user, error, line = self._chat(chat_id), request.env.user, None, None
        if not request.env['fleetops.rate.limit'].sudo()._allow('chat', user.id, 40, 1):
            error = 'That was very fast. Please wait a moment.'
        else:
            try:
                line = chat._say(user, text)
            except (UserError, AccessError) as exc:
                error = str(exc.args[0])
        if inline:
            return request.make_json_response({'error': error, 'line': self._line(line) if line else None})
        if error:
            request.session['fleet_note'] = ['danger', error]
        return request.redirect('/fleet/chat/%d' % chat.id)

    @http.route('/fleet/chat/new', type='http', auth='user', website=True, methods=['POST'], csrf=True)
    def new(self, name='', **post):
        Chats, user = self._chats(), request.env.user
        people = request.env['res.users'].sudo().browse([int(i) for i in request.httprequest.form.getlist('people') if i.isdigit()]).exists()
        try:
            chat = Chats._start(user, people, name)
        except UserError as exc:
            request.session['fleet_note'] = ['danger', str(exc.args[0])]
            return request.redirect('/fleet/chat')
        return request.redirect('/fleet/chat/%d' % chat.id)

    @http.route('/fleet/chat/customer/<int:customer_id>', type='http', auth='user', website=True, methods=['POST'], csrf=True)
    def with_customer(self, customer_id, **post):
        user = request.env.user
        customer = request.env['fleetops.customer'].sudo().browse(customer_id).exists()
        if user._get_fleetops_role() not in ('owner', 'manager') or customer.company_id != user.company_id or not customer.user_id:
            raise NotFound()
        return request.redirect('/fleet/chat/%d' % self._chats()._for_customer(customer).id)

    @http.route('/fleet/chat/unread', type='http', auth='user', website=True, methods=['GET'], sitemap=False)
    def unread(self, **kw):
        found = self._chats()._unread(request.env.user)
        return request.make_json_response({'total': sum(found.values()), 'chats': found}, headers=[('Cache-Control', 'no-store')])

    # ---------------- "no more news" in an email ----------------
    @http.route('/fleet/no-news/<string:token>', type='http', auth='public', website=True, methods=['GET', 'POST'], csrf=True, sitemap=False)
    def no_news(self, token, **post):
        """Opening the link only shows the page, because mail programs open links on their own."""
        customer = request.env['fleetops.customer']._from_stop_link(token)
        done = request.httprequest.method == 'POST' and bool(customer)
        if done:
            customer.no_news = True
        return request.render('fleetops.no_news_page', {'known': bool(customer), 'done': done or customer.no_news, 'company': customer.company_id.name})
