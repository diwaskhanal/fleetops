from odoo import fields, models


class PaymentTransaction(models.Model):
    """Connects Odoo's own online payments to shipments and to subscription invoices."""
    _inherit = 'payment.transaction'

    fleetops_shipment_id = fields.Many2one('fleetops.shipment', string='Shipment', readonly=True, ondelete='restrict', index=True)
    fleetops_invoice_id = fields.Many2one('fleetops.subscription.invoice', string='Subscription invoice', readonly=True,
                                          ondelete='restrict', index=True)

    fleetops_auto_pay = fields.Boolean(string='Agreed to automatic payment', readonly=True)

    def _create_child_transaction(self, amount, is_refund=False, **custom_create_values):
        custom_create_values.setdefault('fleetops_shipment_id', self.fleetops_shipment_id.id)
        custom_create_values.setdefault('fleetops_invoice_id', self.fleetops_invoice_id.id)
        return super()._create_child_transaction(amount, is_refund=is_refund, **custom_create_values)

    def _post_process(self):
        res = super()._post_process()
        for tx in self.filtered(lambda t: t.state == 'done' and t.operation != 'validation'):
            if tx.fleetops_shipment_id:
                tx._fleetops_record_payment()
            if tx.fleetops_invoice_id and tx.operation != 'refund':
                tx.fleetops_invoice_id.sudo()._mark_paid(transaction=tx)
                if tx.token_id and tx.fleetops_auto_pay:
                    tx.fleetops_invoice_id.sudo().subscription_id._auto_pay_start(tx.token_id, tx.create_uid)
        return res

    def _fleetops_record_payment(self):
        """Runs once per transaction, however often the provider repeats its message."""
        self.ensure_one()
        Payment = self.env['fleetops.payment'].sudo()
        if self.child_transaction_ids.filtered(lambda t: t.operation != 'refund'):
            return  # taken in parts: each part is recorded on its own
        if Payment.search_count([('transaction_id', '=', self.id)]):
            return
        refund = self.operation == 'refund'
        Payment.create({
            'shipment_id': self.fleetops_shipment_id.id, 'amount': -abs(self.amount) if refund else self.amount,
            'method': 'refund' if refund else 'online', 'reference': self.provider_reference or self.reference,
            'note': self.provider_id.sudo().name, 'transaction_id': self.id, 'recorded_by': self.env.ref('base.user_root').id})

    def _log_message_on_linked_documents(self, message):
        super()._log_message_on_linked_documents(message)
        for tx in self:
            if tx.fleetops_shipment_id:
                tx.fleetops_shipment_id.sudo().message_post(body=message)
