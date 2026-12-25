import urllib.parse

from odoo import http
from odoo.exceptions import UserError
from odoo.http import request

from odoo.addons.payment.controllers.portal import PaymentPortal

from .admin import FleetopsAdmin


class FleetopsPaymentPortal(PaymentPortal):
    """Paying for a shipment (customer to fleet company) and for a subscription (fleet company
    to the platform). The amount always comes from our own records, never from the browser."""

    def _fleet_payment_values(self, company, amount, currency, reference, transaction_route, landing_route, monthly=False):
        partner = request.env.user.partner_id
        report = {}
        providers = request.env['payment.provider'].sudo()._get_compatible_providers(
            company.id, partner.id, amount, currency_id=currency.id, report=report)
        methods = request.env['payment.method'].sudo()._get_compatible_payment_methods(
            providers.ids, partner.id, currency_id=currency.id, report=report)
        return {
            'reference_prefix': reference, 'amount': amount, 'currency': currency, 'partner_id': partner.id,
            'providers_sudo': providers, 'payment_methods_sudo': methods,
            'tokens_sudo': request.env['payment.token'], 'availability_report': report,
            'show_tokenize_input_mapping': {p.id: bool(monthly and p.allow_tokenization) for p in providers},
            'fleet_monthly': monthly,
            'transaction_route': transaction_route, 'landing_route': landing_route, 'access_token': '',
            'pay_company': company,
        }

    def _fleet_create_transaction(self, company, amount, currency, reference, landing_route, link, kwargs, monthly=False):
        # The payment form always sends a token; here the signed-in user decides, not the token.
        kwargs.pop('access_token', None)
        self._validate_transaction_kwargs(kwargs, additional_allowed_keys=('landing_route',))
        provider = request.env['payment.provider'].sudo().browse(int(kwargs.get('provider_id') or 0)).exists()
        offered = request.env['payment.provider'].sudo()._get_compatible_providers(
            company.id, request.env.user.partner_id.id, amount, currency_id=currency.id)
        if not provider or provider not in offered or kwargs.get('flow') == 'token':
            raise UserError("This way of paying is not available.")
        # Only a subscription can be paid automatically, and only when the owner ticked the box.
        keep = bool(monthly and provider.allow_tokenization and kwargs.get('tokenization_requested') is True)
        kwargs.update({
            'amount': amount, 'currency_id': currency.id, 'partner_id': request.env.user.partner_id.id,
            'reference_prefix': reference, 'landing_route': landing_route, 'tokenization_requested': keep,
            'custom_create_values': dict(link, fleetops_auto_pay=keep)})
        return self._create_transaction(**kwargs)._get_processing_values()

    # ---------------- shipments ----------------
    def _fleet_my_shipment(self, ship_id):
        customer = request.env['fleetops.customer'].sudo().search([('user_id', '=', request.env.user.id)], limit=1)
        ship = request.env['fleetops.shipment'].sudo().browse(ship_id).exists()
        return ship if customer and ship and ship.customer_id == customer else None

    @http.route('/fleet/my/shipments/<int:ship_id>/pay', type='http', auth='user', website=True, methods=['GET'], sitemap=False)
    def fleet_shipment_pay(self, ship_id, **kw):
        ship = self._fleet_my_shipment(ship_id)
        if not ship:
            return request.not_found()
        back = '/fleet/my/shipments/%d' % ship.id
        amount = ship._online_payment_due()
        if not amount:
            return request.redirect(back)
        values = self._fleet_payment_values(ship.company_id, amount, ship.currency_id, ship.name, back + '/transaction', back)
        return request.render('fleetops.portal_pay', dict(values, title='Pay for %s' % ship.name, back=back))

    @http.route('/fleet/my/shipments/<int:ship_id>/transaction', type='jsonrpc', auth='user', website=True)
    def fleet_shipment_transaction(self, ship_id, **kwargs):
        ship = self._fleet_my_shipment(ship_id)
        amount = ship._online_payment_due() if ship else 0.0
        if not amount:
            raise UserError("There is nothing to pay for this shipment.")
        return self._fleet_create_transaction(
            ship.company_id, amount, ship.currency_id, ship.name, '/fleet/my/shipments/%d' % ship.id,
            {'fleetops_shipment_id': ship.id}, kwargs)

    # ---------------- subscription ----------------
    def _fleet_owner_subscription(self):
        user = request.env.user
        if not user.has_group('fleetops.group_fleetops_owner'):
            return None
        return user.company_id._fleet_subscription() or None

    def _fleet_platform_company(self):
        return request.env.ref('base.main_company').sudo()

    @http.route('/fleet/billing', type='http', auth='user', website=True, methods=['GET'], sitemap=False)
    def fleet_billing(self, msg=None, **kw):
        if not request.env.user.has_group('fleetops.group_fleetops_owner'):
            return request.not_found()
        company = request.env.user.company_id
        sub = company._fleet_subscription()
        usage = []
        for what, field, label in (('vehicles', 'max_vehicles', 'Vehicles'), ('drivers', 'max_drivers', 'Drivers'),
                                   ('shipments', 'max_shipments', 'Shipments this month')):
            used, limit = company._fleet_usage(what), sub.plan_id[field]
            usage.append({'label': label, 'used': used, 'limit': limit, 'pct': min(100, round(used * 100 / limit)) if limit else 0})
        cards = request.env['payment.provider'].sudo().search_count(
            [('company_id', '=', self._fleet_platform_company().id), ('state', '!=', 'disabled'), ('allow_tokenization', '=', True)], limit=1)
        admin = FleetopsAdmin()
        return request.render('fleetops.billing_page', {
            **admin._shell(), 'note': None, 'can_save_card': bool(cards),
            'company': company, 'sub': sub, 'usage': usage, 'invoice': sub._open_invoice() if sub else None,
            'plans': request.env['fleetops.plan'].sudo().search([('public', '=', True)]) | sub.plan_id, 'msg': msg})

    def _fleet_billing_action(self, action):
        sub = self._fleet_owner_subscription()
        if not sub:
            return request.not_found()
        # Check with the rights of the user, not as the system.
        sub = sub.with_user(request.env.user)
        try:
            invoice = action(sub)
        except UserError as exc:
            request.env.cr.rollback()
            return request.redirect('/fleet/billing?' + urllib.parse.urlencode({'msg': str(exc)}))
        if invoice and invoice.state == 'open':
            return request.redirect('/fleet/billing/%d/pay' % invoice.id)
        return request.redirect('/fleet/billing')

    @http.route('/fleet/billing/plan', type='http', auth='user', website=True, methods=['POST'], csrf=True)
    def fleet_billing_plan(self, plan_id=0, **post):
        plan = request.env['fleetops.plan'].sudo().browse(int(plan_id) if str(plan_id).isdigit() else 0).exists()
        if not plan or not plan.public:
            return request.not_found()
        return self._fleet_billing_action(lambda sub: sub.choose_plan(plan))

    @http.route('/fleet/billing/subscribe', type='http', auth='user', website=True, methods=['POST'], csrf=True)
    def fleet_billing_subscribe(self, **post):
        return self._fleet_billing_action(lambda sub: sub.subscribe_now())

    @http.route('/fleet/billing/cancel', type='http', auth='user', website=True, methods=['POST'], csrf=True)
    def fleet_billing_cancel(self, stop='1', **post):
        return self._fleet_billing_action(lambda sub: sub.set_cancel(stop == '1'))

    @http.route('/fleet/billing/auto', type='http', auth='user', website=True, methods=['POST'], csrf=True)
    def fleet_billing_auto(self, do='off', **post):
        if do == 'forget':
            return self._fleet_billing_action(lambda sub: sub.forget_card())
        return self._fleet_billing_action(lambda sub: sub.set_auto_pay(do == 'on'))

    def _fleet_my_invoice(self, invoice_id):
        sub = self._fleet_owner_subscription()
        invoice = request.env['fleetops.subscription.invoice'].sudo().browse(invoice_id).exists()
        return invoice if sub and invoice and invoice.subscription_id == sub else None

    @http.route('/fleet/billing/<int:invoice_id>/pay', type='http', auth='user', website=True, methods=['GET'], sitemap=False)
    def fleet_invoice_pay(self, invoice_id, **kw):
        invoice = self._fleet_my_invoice(invoice_id)
        if not invoice:
            return request.not_found()
        amount = invoice._due()
        if not amount:
            return request.redirect('/fleet/billing')
        values = self._fleet_payment_values(self._fleet_platform_company(), amount, invoice.currency_id, invoice.name,
                                            '/fleet/billing/%d/transaction' % invoice.id, '/fleet/billing', monthly=True)
        return request.render('fleetops.portal_pay', dict(
            values, title='%s plan, one month' % invoice.plan_id.name, back='/fleet/billing'))

    @http.route('/fleet/billing/<int:invoice_id>/transaction', type='jsonrpc', auth='user', website=True)
    def fleet_invoice_transaction(self, invoice_id, **kwargs):
        invoice = self._fleet_my_invoice(invoice_id)
        amount = invoice._due() if invoice else 0.0
        if not amount:
            raise UserError("There is nothing to pay.")
        return self._fleet_create_transaction(self._fleet_platform_company(), amount, invoice.currency_id, invoice.name,
                                              '/fleet/billing', {'fleetops_invoice_id': invoice.id}, kwargs, monthly=True)
