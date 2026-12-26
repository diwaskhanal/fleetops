from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged
from odoo.tools import mute_logger

from odoo.addons.payment.tests.http_common import PaymentHttpCommon

from .common import FleetopsCommon


@tagged('post_install', '-at_install')
class TestAutoPay(PaymentHttpCommon, FleetopsCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.main = cls.env.ref('base.main_company')
        npr = cls.env.ref('base.NPR')
        cls.plan, cls.bigger = cls.env['fleetops.plan'].create([
            {'name': 'P', 'monthly_price': 1000, 'currency_id': npr.id}, {'name': 'Q', 'monthly_price': 3000, 'currency_id': npr.id}])
        cls.provider = cls.env['payment.provider'].search([('code', '=', 'demo'), ('company_id', '=', cls.main.id)], limit=1)
        cls.provider.write({'state': 'test', 'is_published': True, 'allow_tokenization': True})
        cls.method = cls.provider.with_context(active_test=False).payment_method_ids.filtered('support_tokenization')[:1]
        cls.method.active = True
        cls.token = cls.env['payment.token'].create({
            'provider_id': cls.provider.id, 'payment_method_id': cls.method.id, 'partner_id': cls.a.owner.partner_id.id,
            'provider_ref': 'ref', 'payment_details': '4242', 'demo_simulated_state': 'done'})
        cls.sub = cls.env['fleetops.subscription']._start_trial(cls.a.company, cls.plan)
        cls.sub._new_invoice(cls.plan)._mark_paid(note='test')
        cls.end = cls.sub.date_end

    def _run(self, day):
        self.env['fleetops.subscription']._cron_daily(today=day)

    def _on(self):
        self.sub._auto_pay_start(self.token, self.a.owner)

    def _txs(self):
        return self.env['payment.transaction'].search([('fleetops_invoice_id', 'in', self.sub.invoice_ids.ids)])

    def test_paid_on_the_due_date_and_only_once(self):
        self._on()
        self._run(self.end - timedelta(days=7))
        invoice = self.sub._open_invoice()
        self.assertTrue(invoice)
        self._run(self.end - timedelta(days=1))
        self.assertFalse(self._txs(), 'never before the due date')
        for _i in range(3):
            self._run(self.end)
        self.assertEqual((len(self._txs()), self._txs().amount, self._txs().company_id), (1, 1000, self.main))
        self.assertEqual((invoice.state, self.sub.state, self.sub.date_end), ('paid', 'active', self.sub._next_end(self.end)))

    def test_nothing_is_taken_when_it_is_off(self):
        self._run(self.end)
        self._on()
        self.sub.with_user(self.a.owner).set_cancel(True)
        self._run(self.end)
        self.sub.with_user(self.a.owner).set_cancel(False)
        self.sub.with_user(self.a.owner).set_auto_pay(False)
        self._run(self.end)
        self.assertFalse(self._txs())

    def test_refused_card(self):
        self.token.demo_simulated_state = 'error'
        self._on()
        self._run(self.end - timedelta(days=1))
        for day in range(8):
            self._run(self.end + timedelta(days=day))
        self.assertEqual((len(self._txs()), self.sub.auto_pay, self.sub.state), (3, False, 'past_due'))
        self._run(self.end + timedelta(days=8))
        self.assertEqual(self.sub.state, 'suspended')
        self.token.demo_simulated_state = 'done'
        self.sub._open_invoice()._mark_paid(note='by hand')
        self.assertEqual((self.sub.state, self.sub.auto_tries), ('active', 0))

    @mute_logger('odoo.addons.fleetops.models.subscription')
    def test_unknown_result_is_not_tried_again(self):
        self._on()
        self._run(self.end - timedelta(days=1))
        with patch.object(type(self.env['payment.transaction']), '_charge_with_token', side_effect=ConnectionError):
            self._run(self.end)
        for day in range(1, 5):
            self._run(self.end + timedelta(days=day))
        self.assertEqual(len(self._txs()), 1)
        self.assertEqual(self.sub._open_invoice()._due(), 0, 'and the owner is not asked for the money either')
        tx = self._txs()
        tx.state = 'done'   # the provider answers later
        tx._post_process()
        self.assertEqual(self.sub.state, 'active')

    def test_pending_payment(self):
        self.token.demo_simulated_state = 'pending'
        self._on()
        self._run(self.end - timedelta(days=1))
        for day in range(4):
            self._run(self.end + timedelta(days=day))
        self.assertEqual((len(self._txs()), self._txs().state), (1, 'pending'))

    def test_unpaid_upgrade_is_never_taken(self):
        self._on()
        upgrade = self.sub.with_user(self.a.owner).choose_plan(self.bigger)
        self.assertEqual(upgrade.kind, 'upgrade')
        upgrade.date -= timedelta(days=1)
        self._run(self.end - timedelta(days=3))
        self.assertEqual(upgrade.state, 'void')
        self._run(self.end)
        self.assertEqual((self._txs().amount, self.sub.plan_id), (1000, self.plan))

    def test_forget_the_card_and_who_may(self):
        self._on()
        for who in (self.a.manager, self.b.owner):
            with self.assertRaises(AccessError):
                self.sub.with_user(who).set_auto_pay(False)
        self.sub.with_user(self.a.owner).forget_card()
        self.assertFalse(self.token.active or self.sub.auto_pay or self.sub.card_name)
        with self.assertRaises(UserError):
            self.sub.with_user(self.a.owner).set_auto_pay(True)
        with self.assertRaises(AccessError):
            self.sub.with_user(self.a.owner).write({'auto_pay': True})

    def _pay_page(self, **changes):
        invoice = self.sub.with_user(self.a.owner).subscribe_now()
        self.authenticate(self.a.owner.login, 'alpha_owner-password')
        page = self.url_open('/fleet/billing/%d/pay' % invoice.id).text
        params = {'provider_id': self.provider.id, 'payment_method_id': self.method.id, 'token_id': None, 'amount': None, 'flow': 'direct',
                  'tokenization_requested': True, 'landing_route': '/x', 'is_validation': False, 'access_token': ''}
        params.update(changes)
        values = self.make_jsonrpc_request('/fleet/billing/%d/transaction' % invoice.id, params)
        tx = self.env['payment.transaction'].search([('reference', '=', values['reference'])])
        tx._process('demo', {'reference': tx.reference, 'payment_details': '4111222233334242', 'simulated_state': 'done'})
        tx._post_process()
        return page

    def test_agreeing_on_the_payment_page(self):
        page = self._pay_page()
        self.assertIn('Pay automatically every month', page)
        self.assertTrue(self.sub.auto_pay and self.sub.auto_pay_since)
        self.assertEqual(self.sub.auto_pay_by, self.a.owner)
        billing = self.url_open('/fleet/billing').text
        self.assertIn('card ending in 4242', billing)
        self.assertNotIn('33334242', billing)
        self.assertEqual(self.sub.payment_token_id.payment_details, '4242')

    def test_not_agreeing(self):
        self._pay_page(tokenization_requested=False)
        self.assertFalse(self.sub.auto_pay or self.sub.payment_token_id)

    def test_foreign_card_is_refused(self):
        invoice = self.sub.with_user(self.a.owner).subscribe_now()
        self.authenticate(self.a.owner.login, 'alpha_owner-password')
        with mute_logger('odoo.http'), self.assertRaises(Exception):
            self.make_jsonrpc_request('/fleet/billing/%d/transaction' % invoice.id, {
                'provider_id': self.provider.id, 'payment_method_id': self.method.id, 'token_id': self.token.id, 'amount': None, 'flow': 'token',
                'tokenization_requested': False, 'landing_route': '/x', 'is_validation': False, 'access_token': ''})
