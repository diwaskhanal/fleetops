from odoo import fields, http
from odoo.http import request

from .admin_engine import Act, Board, Engine, Rows, Section, hello, picture, has_role, show

GREEN, BLUE, AMBER, RED, GREY = 'green', 'blue', 'amber', 'red', 'grey'
STATE = {'trial': BLUE, 'active': GREEN, 'past_due': AMBER, 'suspended': RED, 'cancelled': GREY}

TAB = {'trial': 'trial', 'active': 'active', 'past_due': 'due', 'suspended': 'due', 'cancelled': 'ended'}   # tab with these companies


def everything(env):
    return []


def make_invoice(rec, answers):
    invoice = rec.subscribe_now()
    return '/fleet/platform/invoices/%d' % invoice.id


def confirm_email(rec, answers):
    rec._confirm_owner_email()
    return 'The owner can sign in now.'


def mark_paid(rec, answers):
    rec.payment_note = answers['note'] or False
    rec.action_mark_paid()
    return 'Marked as paid. The subscription is extended.'


def company_cards(records):
    return [{'rec': r, 'pic': picture(r.company_id), 'title': r.company_id.name, 'sub': '%s, %s' % (r.plan_id.name, show(r, 'monthly_price')),
             'side': 'Until %s' % show(r, 'date_end') if r.date_end else '', 'small': '%d vehicle%s' % (r.vehicle_count, '' if r.vehicle_count == 1 else 's'),
             'badge': {'text': show(r, 'state'), 'style': STATE[r.state]}} for r in records]


def invoice_cards(records):
    colours = {'open': AMBER, 'paid': GREEN, 'void': GREY}
    return [{'rec': r, 'pic': picture(r.company_id), 'title': r.company_id.name, 'sub': '%s, %s' % (r.name, r.plan_id.name), 'side': show(r, 'amount'),
             'small': 'Due %s' % show(r, 'due_date') if r.state == 'open' else show(r, 'date'), 'badge': {'text': show(r, 'state'), 'style': colours[r.state]}} for r in records]


def message_cards(records):
    return [{'rec': r, 'pic': picture(r), 'title': r.name, 'sub': '%s · %s' % (show(r, 'topic'), (r.body or '')[:90]), 'side': show(r, 'create_date'), 'small': r.company_name or r.email,
             'badge': {'text': 'New' if r.state == 'new' else 'Answered', 'style': AMBER if r.state == 'new' else GREEN}} for r in records]


companies = Section(
    'companies', 'Companies', 'fleetops.subscription', ['company_id', 'plan_id', 'monthly_price', 'date_end', 'vehicle_count', 'shipment_count', 'auto_pay', 'state'],
    one='Company', cards=company_cards, icon='fa-building-o',
    board=Board('state', [('trial', 'Free trial', BLUE, None), ('active', 'Active', GREEN, None), ('past_due', 'Payment due', AMBER, None), ('suspended', 'Paused', RED, None), ('cancelled', 'Ended', GREY, None)], last=('cancelled',)), menu='Companies', role='platform', create=False, domain=everything, order='id desc', search=['company_id.name', 'plan_id.name'],
    tabs=[('all', 'All', []), ('trial', 'Free trial', [('state', '=', 'trial')]), ('active', 'Active', [('state', '=', 'active')]),
          ('due', 'Payment due or paused', [('state', 'in', ('past_due', 'suspended'))]), ('ended', 'Ended', [('state', '=', 'cancelled')])],
    form=[('Subscription', ['plan_id', 'next_plan_id', 'date_start', 'date_end', 'cancel_at_end', 'auto_pay'], None),
          ('Used', ['vehicle_count', 'driver_count', 'shipment_count'], None)],
    locked=lambda r: {'next_plan_id', 'date_start', 'auto_pay', 'vehicle_count', 'driver_count', 'shipment_count'},
    labels={'vehicle_count': 'Vehicles', 'shipment_count': 'Shipments this month'}, history=True,
    rows=[Rows('invoice_ids', 'Invoices', ['name', 'kind', 'amount', 'due_date', 'state'], locked=lambda r: True)], badges={'state': STATE},
    intro='You see how much each company uses, never what is in it.', empty='No companies yet. They appear here when they sign up.',
    actions=[Act('invoice', 'Make the next invoice', make_invoice, when=lambda r: r.state != 'cancelled', style='primary'),
             Act('email', "Confirm the owner's email by hand", confirm_email, when=lambda r: r._owner_email_pending(),
                 confirm='Did you check that this address belongs to them?')])

invoices = Section(
    'invoices', 'Invoices', 'fleetops.subscription.invoice', ['name', 'company_id', 'plan_id', 'date', 'due_date', 'amount', 'state'], icon='fa-file-text-o', cards=invoice_cards, intro='What companies pay for their plan.',
    menu='Invoices', role='platform', create=False, domain=everything, order='id desc', search=['name', 'company_id.name'],
    tabs=[('open', 'To pay', [('state', '=', 'open')]), ('paid', 'Paid', [('state', '=', 'paid')]), ('all', 'All', [])],
    form=[('Invoice', ['company_id', 'plan_id', 'kind', 'amount', 'date', 'due_date', 'period_start', 'period_end', 'paid_date', 'payment_note'], None)],
    locked=lambda r: True, badges={'state': {'open': AMBER, 'paid': GREEN, 'void': GREY}}, empty='No invoices here.',
    actions=[Act('paid', 'Mark as paid', mark_paid, when=lambda r: r.state == 'open', style='primary',
                 ask=lambda r: [{'name': 'note', 'label': 'How was it paid?', 'type': 'text', 'required': True, 'value': '', 'placeholder': 'Bank transfer, reference 123'}])])

plans = Section(
    'plans', 'Plans', 'fleetops.plan', ['name', 'monthly_price', 'trial_days', 'max_vehicles', 'max_drivers', 'max_shipments', 'subscription_count', 'public'],
    icon='fa-tags', menu='Plans', role='platform', domain=everything, context={'active_test': False}, order='sequence, monthly_price',
    form=[('Plan', ['name', 'tagline', 'currency_id', 'monthly_price', 'trial_days', 'sequence'], None),
          ('Limits (0 means no limit)', ['max_vehicles', 'max_drivers', 'max_shipments'], None),
          ('Included', ['has_online_payments', 'has_tracking', 'has_sms', 'has_route_planning'], None),
          ('Shown', ['public', 'highlight', 'active'], None)],
    labels={'sequence': 'Position', 'active': 'In use'}, delete=lambda r: not r.subscription_count,
    intro='A new price counts from the next invoice of every company on that plan.')


def answered(rec, answers):
    rec.state = 'done' if rec.state == 'new' else 'new'


messages = Section(
    'messages', 'Messages', 'fleetops.message', ['name', 'topic', 'company_name', 'email', 'create_date', 'state'], icon='fa-envelope-o', menu='Messages', role='platform', cards=message_cards,
    create=False, domain=everything, order='id desc', search=['name', 'email', 'company_name', 'body'],
    tabs=[('new', 'New', [('state', '=', 'new')]), ('done', 'Answered', [('state', '=', 'done')]), ('all', 'All', [])],
    form=[('Message', ['name', 'email', 'company_name', 'topic', 'create_date', 'body'], None)], locked=lambda r: True, labels={'create_date': 'Received'},
    badges={'state': {'new': AMBER, 'done': GREEN}}, delete=lambda r: True, count=lambda env: env['fleetops.message'].search_count([('state', '=', 'new')]),
    intro='Sent from the contact page. Answer by email. Messages are deleted after a year.', empty='No messages here.',
    actions=[Act('done', 'Mark as answered', answered, when=lambda r: r.state == 'new', style='primary'),
             Act('reopen', 'Mark as new', answered, when=lambda r: r.state == 'done')])

SECTIONS = {s.key: s for s in (companies, invoices, plans, messages)}


class FleetopsPlatform(Engine, http.Controller):
    """For the team that runs the service."""
    area = '/fleet/platform'
    sections = SECTIONS

    def _denied(self):
        return None if has_role(request.env.user, 'platform') else self._gone()

    def _area_name(self):
        return 'Fleet Ops team'

    def _pages(self):
        return {'top': [('/fleet/platform', 'Overview', 'fa-home')], 'end': [('/fleet/platform/settings', 'Settings', 'fa-cog')]}

    @http.route('/fleet/platform', type='http', auth='user', website=True, methods=['GET'], sitemap=False)
    def overview(self, **kw):
        denied = self._denied()
        if denied:
            return denied
        env = request.env
        Sub, Invoice = env['fleetops.subscription'], env['fleetops.subscription.invoice']
        month = fields.Date.context_today(env.user).replace(day=1)
        by_currency = lambda rows: [currency.format(total) for currency, total in rows] or ['0']   # noqa: E731
        return self._render('fleetops.platform_overview', {
            'hello': hello(), 'colours': STATE, 'new_messages': env['fleetops.message'].search_count([('state', '=', 'new')]),
            'most': max([count for _s, count in Sub._read_group([], ['state'], ['__count'])] + [1]), 'states': [(label, TAB[key], count) for key, label in Sub._fields['state'].selection
                       for count in [Sub.search_count([('state', '=', key)])]],
            'monthly': by_currency(self._monthly(Sub)),
            'received': by_currency(Invoice._read_group([('state', '=', 'paid'), ('paid_date', '>=', month)], ['currency_id'], ['amount:sum'])),
            'open': by_currency(Invoice._read_group([('state', '=', 'open')], ['currency_id'], ['amount:sum'])),
            'late': Invoice.search([('state', '=', 'open'), ('due_date', '<', fields.Date.context_today(env.user))], order='due_date', limit=10),
            'newest': Sub.search([], order='id desc', limit=5)})

    def _monthly(self, Sub):
        totals = {}
        for sub in Sub.search([('state', 'in', ('active', 'past_due'))]):
            totals[sub.currency_id] = totals.get(sub.currency_id, 0) + sub.monthly_price
        return totals.items()

    def _card_providers(self):
        """The platform's own payment accounts that are able to keep a card."""
        providers = request.env['payment.provider'].sudo().search(
            [('company_id', '=', request.env.ref('base.main_company').id), ('state', '!=', 'disabled')])
        return providers, providers.filtered('support_tokenization')

    @http.route('/fleet/platform/settings', type='http', auth='user', website=True, methods=['GET', 'POST'], csrf=True, sitemap=False)
    def settings(self, **post):
        denied = self._denied()
        if denied:
            return denied
        param = request.env['ir.config_parameter'].sudo()   # only the settings below, and only for the platform team
        providers, able = self._card_providers()
        if request.httprequest.method == 'POST':
            param.set_param('fleetops.company_signup', 'on' if post.get('signup') else 'off')
            param.set_param('fleetops.confirm_email', 'on' if post.get('confirm') else 'off')
            request.website.sudo().fleetops_header_stays = bool(post.get('header'))
            able.write({'allow_tokenization': bool(post.get('cards'))})
            self._tell('Saved.')
            return request.redirect('/fleet/platform/settings')
        Users = request.env['res.users'].sudo()
        return self._render('fleetops.platform_settings', {
            'header': request.website.sudo().fleetops_header_stays,
            'signup': param.get_param('fleetops.company_signup', 'on') != 'off', 'confirm': param.get_param('fleetops.confirm_email', 'on') != 'off',
            'can_mail': Users._fleetops_can_mail(), 'providers': providers, 'able': able, 'cards': any(able.mapped('allow_tokenization'))})

    @http.route('/fleet/platform/<string:key>', type='http', auth='user', website=True, methods=['GET'], sitemap=False)
    def section_list(self, key, **query):
        return self._denied() or self._serve_list(key, query)

    @http.route('/fleet/platform/<string:key>/new', type='http', auth='user', website=True, methods=['GET', 'POST'], csrf=True, sitemap=False)
    def section_new(self, key, **post):
        return self._denied() or self._serve_new(key, post)

    @http.route('/fleet/platform/<string:key>/<int:rec_id>', type='http', auth='user', website=True, methods=['GET', 'POST'], csrf=True, sitemap=False)
    def section_record(self, key, rec_id, **post):
        return self._denied() or self._serve_record(key, rec_id, post)

    @http.route('/fleet/platform/<string:key>/<int:rec_id>/do/<string:action>', type='http', auth='user', website=True, methods=['POST'], csrf=True)
    def section_do(self, key, rec_id, action, **post):
        return self._denied() or self._serve_do(key, rec_id, action, post)
