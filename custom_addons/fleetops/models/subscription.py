import logging
from datetime import timedelta

from dateutil.relativedelta import relativedelta
from markupsafe import Markup

from odoo import api, fields, models, modules
from odoo.exceptions import AccessError, UserError, ValidationError

_logger = logging.getLogger(__name__)

RENEWAL_NOTICE_DAYS = 7   # the next invoice is made this many days before the paid time ends
GRACE_DAYS = 7            # after that, a company keeps working for this many days
AUTO_PAY_RETRY_DAYS = (2, 2)   # tries again 2 days after the first try, and once more 2 days later
LIMITS = {
    'vehicles': ('max_vehicles', 'vehicles'),
    'drivers': ('max_drivers', 'drivers'),
    'shipments': ('max_shipments', 'shipments this month'),
}
FEATURES = {
    'online_payments': 'Online payments from customers',
    'tracking': 'Live vehicle tracking',
    'sms': 'SMS to customers',
    'route_planning': 'Route planning',
}


class FleetopsPlan(models.Model):
    _name = 'fleetops.plan'
    _description = 'Subscription Plan'
    _order = 'sequence, monthly_price, id'

    name = fields.Char(required=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    public = fields.Boolean(string='Show on the price page', default=True)
    highlight = fields.Boolean(string='Mark as most popular')
    tagline = fields.Char()
    currency_id = fields.Many2one('res.currency', required=True,
                                  default=lambda self: self.env.ref('base.NPR', raise_if_not_found=False) or self.env.company.currency_id)
    monthly_price = fields.Monetary(string='Price per month', currency_field='currency_id')
    trial_days = fields.Integer(string='Free trial (days)', default=14)
    max_vehicles = fields.Integer(string='Vehicles', help='0 means no limit.')
    max_drivers = fields.Integer(string='Drivers', help='0 means no limit.')
    max_shipments = fields.Integer(string='Shipments per month', help='0 means no limit.')
    has_online_payments = fields.Boolean(string=FEATURES['online_payments'], default=True)
    has_tracking = fields.Boolean(string=FEATURES['tracking'], default=True)
    has_sms = fields.Boolean(string=FEATURES['sms'], default=True)
    has_route_planning = fields.Boolean(string=FEATURES['route_planning'], default=True)
    subscription_count = fields.Integer(compute='_compute_subscription_count', string='Companies')

    @api.constrains('monthly_price', 'trial_days', 'max_vehicles', 'max_drivers', 'max_shipments')
    def _check_values(self):
        for rec in self:
            if min(rec.monthly_price, rec.trial_days, rec.max_vehicles, rec.max_drivers, rec.max_shipments) < 0:
                raise ValidationError("Prices, trial days and limits cannot be negative.")

    def _compute_subscription_count(self):
        for rec in self:
            rec.subscription_count = self.env['fleetops.subscription'].sudo().search_count(
                [('plan_id', '=', rec.id), ('state', '!=', 'cancelled')])

    def _bullets(self):
        """What is in the plan, as short lines for the price page."""
        self.ensure_one()
        lines = []
        for field, label in (('max_vehicles', 'vehicles'), ('max_drivers', 'drivers'), ('max_shipments', 'shipments a month')):
            lines.append(('Up to {:,} {}'.format(self[field], label)) if self[field] else 'Unlimited %s' % label)
        return lines + [label for key, label in FEATURES.items() if self['has_' + key]]


class FleetopsSubscription(models.Model):
    _name = 'fleetops.subscription'
    _description = 'Company Subscription'
    _inherit = ['mail.thread']
    _order = 'id desc'
    _rec_name = 'company_id'

    company_id = fields.Many2one('res.company', required=True, ondelete='cascade', index=True)
    plan_id = fields.Many2one('fleetops.plan', required=True, tracking=True, ondelete='restrict')
    next_plan_id = fields.Many2one('fleetops.plan', string='Changes to', tracking=True, ondelete='restrict')
    state = fields.Selection([
        ('trial', 'Free trial'), ('active', 'Active'), ('past_due', 'Payment due'),
        ('suspended', 'Paused'), ('cancelled', 'Ended')], default='trial', required=True, tracking=True, index=True)
    date_start = fields.Date(default=fields.Date.context_today, required=True)
    date_end = fields.Date(string='Paid or free until', required=True, tracking=True)
    billing_day = fields.Integer(help='Day of the month a new period starts.')
    cancel_at_end = fields.Boolean(string='Stop at the end of this period', tracking=True)
    ever_paid = fields.Boolean(readonly=True)
    # Automatic monthly payment with a card that the provider keeps. We never see the card number.
    auto_pay = fields.Boolean(string='Pay automatically', readonly=True, tracking=True, copy=False)
    payment_token_id = fields.Many2one('payment.token', string='Saved card', readonly=True, copy=False, ondelete='set null',
                                       groups='base.group_system')
    card_name = fields.Char(compute='_compute_card_name', string='Card')
    auto_pay_since = fields.Datetime(string='Automatic payment agreed on', readonly=True, copy=False)
    auto_pay_by = fields.Many2one('res.users', string='Agreed by', readonly=True, copy=False)
    auto_tries = fields.Integer(readonly=True, copy=False)
    auto_next_date = fields.Date(string='Next try', readonly=True, copy=False)
    currency_id = fields.Many2one(related='plan_id.currency_id')
    monthly_price = fields.Monetary(related='plan_id.monthly_price', currency_field='currency_id', store=True)
    invoice_ids = fields.One2many('fleetops.subscription.invoice', 'subscription_id', string='Invoices')
    # The platform team sees how much is used, never what is in it.
    vehicle_count = fields.Integer(compute='_compute_usage', string='Vehicles')
    driver_count = fields.Integer(compute='_compute_usage', string='Drivers')
    shipment_count = fields.Integer(compute='_compute_usage', string='Shipments this month')

    _company_unique = models.Constraint('UNIQUE(company_id)', 'This company already has a subscription.')

    def _compute_card_name(self):
        for rec in self:
            token = rec.sudo().payment_token_id
            digits = ''.join(c for c in token.payment_details or '' if c.isdigit())[-4:]
            rec.card_name = ('card ending in %s' % digits if digits else 'saved card') if token.active else False

    def _compute_usage(self):
        for rec in self:
            rec.vehicle_count = rec.company_id._fleet_usage('vehicles')
            rec.driver_count = rec.company_id._fleet_usage('drivers')
            rec.shipment_count = rec.company_id._fleet_usage('shipments')

    @api.model
    def _start_trial(self, company, plan):
        today = fields.Date.context_today(self)
        return self.sudo().create({'company_id': company.id, 'plan_id': plan.id, 'state': 'trial',
                                   'date_start': today, 'date_end': today + timedelta(days=plan.trial_days)})

    def _open_invoice(self):
        self.ensure_one()
        return self.sudo().invoice_ids.filtered(lambda i: i.state == 'open')[:1]

    def _owners(self):
        self.ensure_one()
        group = self.env.ref('fleetops.group_fleetops_owner')
        return self.env['res.users'].sudo().search([
            ('company_id', '=', self.company_id.id), ('group_ids', 'in', group.id), ('share', '=', False)])

    def _check_platform(self):
        if not self.env.su and not self.env.user.has_group('fleetops.group_fleetops_platform'):
            raise AccessError("Only the platform team can do this.")

    def _owner_email_pending(self):
        self._check_platform()
        return bool(self._owners().filtered('fleetops_email_pending'))

    def _confirm_owner_email(self):
        self._check_platform()
        for owner in self._owners().filtered('fleetops_email_pending'):
            owner._fleetops_set_confirmed()
            self.sudo().message_post(body="%s confirmed the owner's email address by hand." % self.env.user.name)

    def _tell_owners(self, subject, text):
        base = self.env['ir.config_parameter'].sudo().get_param('web.base.url', '')
        for rec in self:
            for email in filter(None, rec._owners().mapped('email')):
                body = Markup('<p>%s</p><p><a href="%s/fleet/billing">Open your subscription</a></p>') % (text, base)
                self.env['mail.mail'].sudo().create({'subject': subject, 'body_html': body, 'email_to': email, 'auto_delete': True})

    # ---------------- invoices ----------------
    def _new_invoice(self, plan, amount=None, kind='renewal'):
        self.ensure_one()
        today = fields.Date.context_today(self)
        self._void_open_invoices()
        invoice = self.env['fleetops.subscription.invoice'].sudo().create({
            'subscription_id': self.id, 'plan_id': plan.id, 'kind': kind, 'currency_id': plan.currency_id.id,
            'amount': plan.currency_id.round(plan.monthly_price if amount is None else amount),
            'due_date': today if kind == 'upgrade' else max(today, self.date_end)})
        if not invoice.amount:
            invoice._mark_paid()
        return invoice

    def _void_open_invoices(self):
        """Never cancel an invoice while a payment for it is on its way."""
        for invoice in self.sudo().invoice_ids.filtered(lambda i: i.state == 'open'):
            if invoice.transaction_ids.filtered(lambda t: t.state in ('pending', 'authorized', 'done')
                                                or (t.operation == 'offline' and t.state == 'draft')):
                raise UserError("A payment for %s is being processed. Please wait until it is finished." % invoice.name)
            invoice.state = 'void'

    def _next_end(self, start):
        """One month later, on the usual billing day where the month has one."""
        self.ensure_one()
        return start + relativedelta(months=1, day=self.billing_day or start.day)

    def _apply_payment(self, invoice):
        self.ensure_one()
        today = fields.Date.context_today(self)
        if invoice.kind == 'upgrade' or self.state in ('suspended', 'cancelled'):
            start = today
            self.billing_day = start.day
        else:
            start = self.date_end   # paying early never costs days, paying late does not add any
        self.billing_day = self.billing_day or start.day
        end = self._next_end(start)
        invoice.write({'period_start': start, 'period_end': end})
        values = {'plan_id': invoice.plan_id.id, 'date_end': end, 'state': 'active', 'cancel_at_end': False,
                  'ever_paid': self.ever_paid or invoice.amount > 0, 'auto_tries': 0, 'auto_next_date': False}
        if self.next_plan_id == invoice.plan_id or invoice.kind == 'upgrade':
            values['next_plan_id'] = False
        self.write(values)

    # ---------------- what an owner can do ----------------
    def _check_owner(self):
        self.ensure_one()
        user = self.env.user
        if self.env.su or user.has_group('fleetops.group_fleetops_platform'):
            return
        if not user.has_group('fleetops.group_fleetops_owner') or self.sudo().company_id not in user.company_ids:
            raise AccessError("Only the company owner can change the subscription.")

    def _upgrade_price(self, plan):
        """Full price of the new plan minus the unused days of the current one."""
        self.ensure_one()
        left = max(0, (self.date_end - fields.Date.context_today(self)).days)
        start = self.date_end - relativedelta(months=1)
        unused = self.plan_id.monthly_price * min(1.0, left / max(1, (self.date_end - start).days))
        return max(0.0, plan.currency_id.round(plan.monthly_price - unused))

    def choose_plan(self, plan):
        """Change the plan. Returns the invoice to pay, if there is one."""
        self._check_owner()
        rec = self.sudo()
        plan = plan.sudo()
        if not plan.active:
            raise UserError("This plan is no longer offered.")
        invoices = rec.env['fleetops.subscription.invoice']
        rec.cancel_at_end = False
        if rec.state == 'active' and plan == rec.plan_id:
            if rec.next_plan_id or rec._open_invoice().plan_id not in (rec.plan_id, rec.env['fleetops.plan']):
                rec._void_open_invoices()
                rec.next_plan_id = False
            return rec._open_invoice()
        if rec.state == 'active' and rec.ever_paid and plan.currency_id == rec.plan_id.currency_id \
                and plan.monthly_price > rec.plan_id.monthly_price:
            return rec._new_invoice(plan, rec._upgrade_price(plan), kind='upgrade')
        if rec.state == 'active':
            rec._void_open_invoices()
            rec.next_plan_id = plan
            return invoices
        rec._void_open_invoices()
        rec.write({'plan_id': plan.id, 'next_plan_id': False})
        return invoices if rec.state == 'trial' else rec._new_invoice(plan)

    def subscribe_now(self):
        """Invoice for the next month, for a company that wants to pay before it has to."""
        self._check_owner()
        rec = self.sudo()
        return rec._open_invoice() or rec._new_invoice(rec.next_plan_id or rec.plan_id)

    def set_cancel(self, stop):
        self._check_owner()
        rec = self.sudo()
        if stop:
            rec._void_open_invoices()
        rec.cancel_at_end = bool(stop)

    # ---------------- automatic payment ----------------
    def _auto_pay_start(self, token, user):
        """The owner ticked the box on the payment page, and the payment with that card went through."""
        self.ensure_one()
        # Providers send the last digits only. If one ever sends more, it is not kept.
        if len(token.payment_details or '') > 4:
            token.sudo().payment_details = token.payment_details[-4:]
        self.sudo().write({'auto_pay': True, 'payment_token_id': token.id, 'auto_pay_by': user.id,
                           'auto_pay_since': fields.Datetime.now(), 'auto_tries': 0, 'auto_next_date': False})

    def set_auto_pay(self, on):
        self._check_owner()
        rec = self.sudo()
        if on and not rec.payment_token_id.active:
            raise UserError("There is no saved card. Tick the box for automatic payment the next time you pay.")
        rec.write({'auto_pay': bool(on), 'auto_tries': 0, 'auto_next_date': False})
        if on:
            rec.write({'auto_pay_since': fields.Datetime.now(), 'auto_pay_by': self.env.user.id})

    def forget_card(self):
        self._check_owner()
        rec = self.sudo()
        token = rec.payment_token_id
        rec.write({'auto_pay': False, 'payment_token_id': False})
        if token.active:
            token.active = False   # this also tells the provider, where the provider supports it

    def _auto_pay_commit(self):
        """Money cannot be rolled back, so what we know about a payment is saved before and after it."""
        if not modules.module.current_test:
            self.env.cr.commit()

    def _auto_pay_failed(self, invoice, today, reason):
        self.ensure_one()
        tries = self.auto_tries + 1
        if tries <= len(AUTO_PAY_RETRY_DAYS) and self.payment_token_id.active:
            again = today + timedelta(days=AUTO_PAY_RETRY_DAYS[tries - 1])
            self.write({'auto_tries': tries, 'auto_next_date': again})
            text = 'We could not take the payment of %s for %s. We try again on %s. You can also pay by hand.' % (
                invoice.currency_id.format(invoice.amount), invoice.name, again)
        else:
            self.write({'auto_pay': False, 'auto_tries': 0, 'auto_next_date': False})
            text = 'We could not take the payment of %s for %s, so automatic payment is now switched off. Please pay by hand.' % (
                invoice.currency_id.format(invoice.amount), invoice.name)
        self.message_post(body='Automatic payment of %s failed: %s' % (invoice.name, reason or 'no reason given'))
        self._tell_owners('Your payment did not go through', text)

    def _auto_pay_run(self, today):
        """Pay the open invoice with the saved card, from the last paid day on. At most one payment is ever under way."""
        self.ensure_one()
        invoice = self._open_invoice()
        # An upgrade is only paid by hand: the owner may have changed their mind on the payment page.
        if (not self.auto_pay or self.cancel_at_end or not invoice or invoice.kind != 'renewal' or not invoice._due()
                or today < max(invoice.due_date, self.auto_next_date or invoice.due_date)):
            return
        if invoice.transaction_ids.filtered(lambda t: t.state == 'pending'):
            return
        failed = invoice.transaction_ids.filtered(
            lambda t: t.operation == 'offline' and t.state in ('error', 'cancel') and t.create_date >= self.auto_pay_since)
        if len(failed) > self.auto_tries:   # refused some time after we asked
            return self._auto_pay_failed(invoice, today, failed.sorted('id')[-1:].state_message)
        token = self.payment_token_id
        provider = token.provider_id
        if not token.active or provider.state == 'disabled':
            return self._auto_pay_failed(invoice, today, 'the card or the payment provider is no longer available')
        Transaction = self.env['payment.transaction'].sudo()
        tx = Transaction.create({
            'provider_id': provider.id, 'payment_method_id': token.payment_method_id.id, 'token_id': token.id,
            'reference': Transaction._compute_reference(provider.code, prefix=invoice.name),
            'amount': invoice.amount, 'currency_id': invoice.currency_id.id, 'partner_id': token.partner_id.id,
            'operation': 'offline', 'fleetops_invoice_id': invoice.id})
        self._auto_pay_commit()
        try:
            tx._charge_with_token()
        except Exception:
            # The provider may or may not have taken the money. The payment stays open, so nothing is taken twice.
            _logger.exception('Automatic payment %s has an unknown result', tx.reference)
            self.message_post(body='The result of the automatic payment %s is not known. Please check it with the payment provider.' % tx.reference)
            self._auto_pay_commit()
            return
        self._auto_pay_commit()
        if tx.state == 'done':
            tx._post_process()
            self._tell_owners('Thank you for your payment', '%s for %s was paid automatically with your saved card.' % (
                invoice.currency_id.format(invoice.amount), invoice.name))
        elif tx.state in ('error', 'cancel'):
            self._auto_pay_failed(invoice, today, tx.state_message)
        self._auto_pay_commit()

    # ---------------- every day ----------------
    @api.model
    def _cron_daily(self, today=None):
        today = today or fields.Date.context_today(self)
        for rec in self.sudo().search([('auto_pay', '=', True), ('state', '!=', 'cancelled')]):
            try:
                rec._auto_pay_run(today)
            except Exception:
                _logger.exception('Automatic payment failed for company %s', rec.company_id.id)
                if not modules.module.current_test:
                    self.env.cr.rollback()
        for rec in self.sudo().search([('state', '!=', 'cancelled')]):
            try:
                with self.env.cr.savepoint():
                    rec._daily(today)
            except Exception:
                _logger.exception('Subscription check failed for company %s', rec.company_id.id)

    def _daily(self, today):
        self.ensure_one()
        left = (self.date_end - today).days
        plan = self.next_plan_id or self.plan_id
        if self.cancel_at_end:
            if left < 0:
                self.state = 'cancelled'
                self._tell_owners('Your subscription has ended',
                                  'Your data is still there. You can start again at any time.')
            return
        waiting = self._open_invoice()
        if (waiting.kind == 'upgrade' and waiting.date < today and left <= RENEWAL_NOTICE_DAYS and waiting._due()
                and not waiting.transaction_ids.filtered(lambda t: t.state == 'pending')):
            waiting.state = 'void'   # an upgrade that was never paid must not block the normal monthly invoice
        if left <= RENEWAL_NOTICE_DAYS and self.state in ('trial', 'active') and not self._open_invoice():
            invoice = self._new_invoice(plan)
            if invoice.state == 'paid':
                return
            text = '%s: %s for the %s plan, due on %s.' % (
                invoice.name, invoice.currency_id.format(invoice.amount), plan.name, invoice.due_date)
            if self.auto_pay:
                text += ' It is paid automatically on that day with your saved card, so you do not have to do anything.'
            self._tell_owners('Your next invoice is ready', text)
        if left >= 0:
            return
        state = 'past_due' if -left <= GRACE_DAYS else 'suspended'
        if self.state != state and self.state != 'suspended':
            self.state = state
            if state == 'past_due':
                self._tell_owners('Payment is due', 'Please pay by %s so that your team can keep adding shipments.' % (
                    self.date_end + timedelta(days=GRACE_DAYS)))
            else:
                self._tell_owners('Your account is paused', 'You can still see everything and finish trips that are on '
                                  'the road. New shipments are possible again as soon as the open invoice is paid.')


class FleetopsSubscriptionInvoice(models.Model):
    _name = 'fleetops.subscription.invoice'
    _description = 'Subscription Invoice'
    _order = 'id desc'

    name = fields.Char(string='Number', readonly=True, default='New', copy=False)
    subscription_id = fields.Many2one('fleetops.subscription', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='subscription_id.company_id', store=True, index=True)
    plan_id = fields.Many2one('fleetops.plan', required=True, ondelete='restrict')
    kind = fields.Selection([('renewal', 'Monthly'), ('upgrade', 'Upgrade')], default='renewal', required=True)
    currency_id = fields.Many2one('res.currency', required=True)
    amount = fields.Monetary(currency_field='currency_id')
    date = fields.Date(default=fields.Date.context_today)
    due_date = fields.Date()
    period_start = fields.Date(readonly=True)
    period_end = fields.Date(readonly=True)
    state = fields.Selection([('open', 'To pay'), ('paid', 'Paid'), ('void', 'Cancelled')], default='open', index=True)
    paid_date = fields.Date(readonly=True)
    payment_note = fields.Char(string='How it was paid')
    transaction_ids = fields.One2many('payment.transaction', 'fleetops_invoice_id')

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', 'New') == 'New':
                vals['name'] = self.env['ir.sequence'].sudo().next_by_code('fleetops.subscription.invoice') or 'New'
        return super().create(vals_list)

    def _due(self):
        """What can be paid online now. 0 when paid, cancelled, or when money is already on its way."""
        self.ensure_one()
        # An automatic payment without a known result also counts: better ask later than take money twice.
        on_its_way = self.sudo().transaction_ids.filtered(
            lambda t: t.state in ('authorized', 'done') or (t.operation == 'offline' and t.state in ('draft', 'pending')))
        return 0.0 if self.state != 'open' or on_its_way else self.amount

    def _mark_paid(self, transaction=None, note=None):
        """Safe to call twice: only the first call extends the subscription."""
        for rec in self:
            self.env.cr.execute('SELECT state FROM fleetops_subscription_invoice WHERE id = %s FOR UPDATE', [rec.id])
            if rec.state == 'paid':
                if transaction and transaction not in rec.transaction_ids.filtered(lambda t: t.state == 'done').sorted('id')[:1]:
                    rec.subscription_id.message_post(body='%s was paid twice (%s). The second payment should be refunded.' % (
                        rec.name, transaction.reference))
                continue
            rec.write({'state': 'paid', 'paid_date': fields.Date.context_today(rec),
                       'payment_note': note or (transaction and 'Online: %s' % transaction.reference) or 'Nothing to pay'})
            rec.subscription_id._apply_payment(rec)

    def action_mark_paid(self):
        """The platform team received the money another way, for example by bank transfer."""
        if not self.env.user.has_group('fleetops.group_fleetops_platform'):
            raise AccessError("Only the platform team can do this.")
        for rec in self:
            if rec.state != 'open':
                raise UserError("Only an open invoice can be marked as paid.")
            rec._mark_paid(note=rec.payment_note or 'Recorded by %s' % self.env.user.name)


class ResCompany(models.Model):
    _inherit = 'res.company'

    fleetops_subscription_ids = fields.One2many('fleetops.subscription', 'company_id')

    def _fleet_subscription(self):
        """The subscription, or nothing for a company that is not managed by plans
        (for example when a fleet runs this software for itself)."""
        self.ensure_one()
        return self.sudo().fleetops_subscription_ids[:1]

    def _fleet_usage(self, what):
        self.ensure_one()
        mine = [('company_id', '=', self.id)]
        if what == 'shipments':
            month = fields.Datetime.now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
            return self.env['fleetops.shipment'].sudo().search_count(mine + [('create_date', '>=', month)])
        return self.env['fleetops.vehicle' if what == 'vehicles' else 'fleetops.driver'].sudo().search_count(mine)

    def _fleet_is_active(self):
        self.ensure_one()
        return self._fleet_subscription().state not in ('suspended', 'cancelled')

    def _fleet_check_active(self):
        for company in self:
            if not company._fleet_is_active():
                raise UserError("The subscription of %s is paused, so nothing new can be added. "
                                "The company owner can start it again on the Subscription page." % company.sudo().name)

    def _fleet_check_can_add(self, what, count=1):
        self.ensure_one()
        self._fleet_check_active()
        field, label = LIMITS[what]
        limit = self._fleet_subscription().plan_id[field]
        if limit and self._fleet_usage(what) + count > limit:
            raise UserError("Your plan includes %d %s. Move to a bigger plan on the Subscription page to add more." % (limit, label))

    def _fleet_has_feature(self, feature):
        self.ensure_one()
        subscription = self._fleet_subscription()
        return not subscription or bool(subscription.plan_id['has_' + feature])

    def _fleet_require_feature(self, feature):
        self.ensure_one()
        if not self._fleet_has_feature(feature):
            raise UserError("%s is not part of your plan. You can change your plan on the Subscription page." % FEATURES[feature])
