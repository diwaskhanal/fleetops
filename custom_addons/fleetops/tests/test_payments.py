from odoo.exceptions import UserError
from odoo.tests import tagged
from odoo.tools import mute_logger

from odoo.addons.payment.tests.http_common import PaymentHttpCommon

from .common import FleetopsCommon


@tagged('post_install', '-at_install')
class TestOnlinePayments(PaymentHttpCommon, FleetopsCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.npr = cls.env.ref('base.NPR')
        cls.provider_a = cls._provider_for(cls.a.company)
        cls.provider_b = cls._provider_for(cls.b.company)
        cls.env['fleetops.proof.config']._for_company(cls.a.company).online_payment = 'confirmed'
        cls.a.shipment.action_confirm()

    @classmethod
    def _provider_for(cls, company):
        provider = cls.dummy_provider.copy({'company_id': company.id})
        provider.write({'state': 'test', 'is_published': True, 'available_currency_ids': [(6, 0, [])],
                        'redirect_form_view_id': cls.dummy_provider.redirect_form_view_id.id,
                        'payment_method_ids': [(6, 0, cls.pm_unknown.ids)]})
        return provider

    def _tx(self, amount=None, state='done', **vals):
        return self.env['payment.transaction'].create(dict({
            'provider_id': self.provider_a.id, 'payment_method_id': self.pm_unknown.id, 'currency_id': self.npr.id,
            'amount': self.a.shipment.balance if amount is None else amount, 'partner_id': self.a.portal.partner_id.id,
            'reference': 'T-%s' % self.env['payment.transaction'].search_count([]), 'state': state,
            'operation': 'online_redirect', 'fleetops_shipment_id': self.a.shipment.id}, **vals))

    def _start(self, ship, **changes):
        params = {'provider_id': self.provider_a.id, 'payment_method_id': self.pm_unknown.id, 'token_id': None, 'amount': None,
                  'flow': 'redirect', 'tokenization_requested': False, 'landing_route': '/x', 'is_validation': False, 'access_token': ''}
        params.update(changes)
        return self.make_jsonrpc_request('/fleet/my/shipments/%d/transaction' % ship.id, params)

    # ---------------- recording ----------------
    def test_payment_is_recorded_once(self):
        tx = self._tx()
        total = tx.amount
        for _again in range(3):
            tx._post_process()
        ship = self.a.shipment
        self.assertEqual(len(ship.payment_ids), 1)
        self.assertEqual((ship.payment_state, ship.amount_paid, ship.payment_ids.method), ('paid', total, 'online'))
        self.assertEqual(ship._online_payment_due(), 0)

    def test_unfinished_payment_is_not_recorded(self):
        for state in ('draft', 'pending', 'cancel', 'error'):
            self._tx(state=state)._post_process()
        self.assertFalse(self.a.shipment.payment_ids)

    def test_money_on_its_way_is_not_asked_for_again(self):
        due = self.a.shipment._online_payment_due()
        self._tx(amount=due - 100)
        self.a.shipment.invalidate_recordset()
        self.assertAlmostEqual(self.a.shipment._online_payment_due(), 100, places=2)

    def test_refund(self):
        tx = self._tx()
        tx._post_process()
        refund = tx._create_child_transaction(200, is_refund=True)
        refund.state = 'done'
        refund._post_process()
        refund._post_process()
        self.assertAlmostEqual(self.a.shipment.balance, 200, places=2)
        self.assertEqual(self.a.shipment.payment_state, 'partial')

    def test_when_customers_can_pay(self):
        cfg = self.env['fleetops.proof.config']._for_company(self.a.company)
        self.assertGreater(self.a.shipment._online_payment_due(), 0)
        cfg.online_payment = 'delivered'
        self.assertEqual(self.a.shipment._online_payment_due(), 0)
        cfg.online_payment = 'off'
        self.assertEqual(self.a.shipment._online_payment_due(), 0)

    # ---------------- by hand ----------------
    def test_cancelling_a_payment(self):
        pay = self.env['fleetops.payment'].with_user(self.a.manager).create({'shipment_id': self.a.shipment.id, 'amount': 500})
        with self.assertRaises(UserError):
            pay._void('typo')
        with self.assertRaises(UserError):
            pay.with_user(self.a.owner)._void('  ')
        pay.with_user(self.a.owner)._void('Entered twice')
        self.assertEqual((pay.state, self.a.shipment.amount_paid), ('void', 0))
        with self.assertRaises(UserError):
            self._online_payment()._void('no')

    def _online_payment(self):
        self._tx()._post_process()
        return self.a.shipment.payment_ids.filtered('transaction_id').with_user(self.a.owner)

    def test_online_method_cannot_be_typed_in(self):
        with self.assertRaises(UserError):
            self.env['fleetops.payment'].with_user(self.a.manager).create(
                {'shipment_id': self.a.shipment.id, 'amount': 5, 'method': 'online'})

    # ---------------- pages ----------------
    def test_customer_pays_the_right_amount(self):
        self.authenticate(self.a.portal.login, 'alpha_customer-password')
        page = self.url_open('/fleet/my/shipments/%d/pay' % self.a.shipment.id)
        self.assertIn('o_payment_form', page.text)
        values = self._start(self.a.shipment, amount=1)   # the browser asks to pay 1
        tx = self.env['payment.transaction'].search([('reference', '=', values['reference'])])
        self.assertAlmostEqual(tx.amount, self.a.shipment.balance, places=2)
        self.assertEqual((tx.fleetops_shipment_id, tx.partner_id, tx.company_id), (self.a.shipment, self.a.portal.partner_id, self.a.company))

    @mute_logger('odoo.http', 'odoo.addons.base.models.ir_rule')
    def test_foreign_shipment_and_provider_are_refused(self):
        self.authenticate(self.b.portal.login, 'beta_customer-password')
        self.assertEqual(self.url_open('/fleet/my/shipments/%d/pay' % self.a.shipment.id).status_code, 404)
        with self.assertRaises(Exception):
            self._start(self.a.shipment)
        self.authenticate(self.a.portal.login, 'alpha_customer-password')
        with self.assertRaises(Exception):
            self._start(self.a.shipment, provider_id=self.provider_b.id)
        with self.assertRaises(Exception):
            self._start(self.a.shipment, fleetops_shipment_id=self.b.shipment.id)
        self.assertFalse(self.env['payment.transaction'].search([('fleetops_shipment_id', '!=', False)]))

    def test_subscription_is_paid_to_the_platform(self):
        main = self.env.ref('base.main_company')
        provider = self._provider_for(main)
        plan = self.env['fleetops.plan'].create({'name': 'P', 'monthly_price': 1000, 'currency_id': self.npr.id})
        sub = self.env['fleetops.subscription']._start_trial(self.a.company, plan)
        self.authenticate(self.a.owner.login, 'alpha_owner-password')
        page = self.url_open('/fleet/billing/subscribe', data={'csrf_token': self.csrf_token()})
        invoice = sub._open_invoice()
        self.assertTrue(page.url.endswith('/fleet/billing/%d/pay' % invoice.id), page.url)
        values = self.make_jsonrpc_request('/fleet/billing/%d/transaction' % invoice.id, {
            'provider_id': provider.id, 'payment_method_id': self.pm_unknown.id, 'token_id': None, 'amount': 1, 'flow': 'redirect',
            'tokenization_requested': False, 'landing_route': '/x', 'is_validation': False, 'access_token': ''})
        tx = self.env['payment.transaction'].search([('reference', '=', values['reference'])])
        self.assertEqual((tx.amount, tx.company_id), (1000, main))
        tx.state = 'done'
        tx._post_process()
        tx._post_process()
        self.assertEqual((invoice.state, sub.state), ('paid', 'active'))

    def csrf_token(self):
        from odoo.http import Request
        return Request.csrf_token(self)

    # ---------------- connecting a provider ----------------
    def test_owner_connects_only_the_own_company(self):
        if 'demo' not in dict(self.env['payment.provider']._fields['code']._description_selection(self.env)):
            self.skipTest('payment_demo is not installed')
        Setup = self.env['fleetops.payment.setup']
        with self.assertRaises(UserError):
            Setup.with_user(self.a.owner).create({'code': 'demo', 'company_id': self.b.company.id}).action_save()
        Setup.with_user(self.a.owner).create({'code': 'demo', 'mode': 'test', 'when': 'delivered'}).action_save()
        made = self.env['payment.provider'].search([('code', '=', 'demo'), ('company_id', '=', self.a.company.id)])
        self.assertEqual((len(made), made.state, made.is_published), (1, 'test', True))
        self.assertFalse(self.env['payment.provider'].search([('code', '=', 'demo'), ('company_id', '=', self.b.company.id), ('state', '!=', 'disabled')]))
        with self.assertRaises(UserError):
            Setup.with_user(self.a.manager).create({'code': 'demo'})
