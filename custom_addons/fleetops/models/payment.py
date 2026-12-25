from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError


class FleetopsPayment(models.Model):
    """Money received for a shipment. A record is never changed or deleted afterwards:
    a mistake is cancelled by the owner, with a reason, and stays visible."""
    _name = 'fleetops.payment'
    _description = 'Shipment Payment'
    _order = 'date desc, id desc'

    EDITABLE = {'reference', 'note'}

    shipment_id = fields.Many2one('fleetops.shipment', required=True, ondelete='restrict', index=True)
    company_id = fields.Many2one('res.company', related='shipment_id.company_id', store=True, index=True)
    currency_id = fields.Many2one('res.currency', related='shipment_id.currency_id')
    amount = fields.Monetary(required=True, currency_field='currency_id')
    method = fields.Selection([('cash', 'Cash'), ('bank', 'Bank transfer'), ('wallet', 'Mobile wallet'),
                               ('cheque', 'Cheque'), ('online', 'Online'), ('refund', 'Online refund'), ('other', 'Other')],
                              required=True, default='cash')
    reference = fields.Char()
    date = fields.Date(default=fields.Date.context_today, required=True)
    note = fields.Char()
    recorded_by = fields.Many2one('res.users', default=lambda self: self.env.user, readonly=True)
    transaction_id = fields.Many2one('payment.transaction', string='Online transaction', readonly=True, copy=False,
                                     ondelete='restrict', groups='fleetops.group_fleetops_manager')
    state = fields.Selection([('recorded', 'Received'), ('void', 'Cancelled')], default='recorded', readonly=True, copy=False)
    void_reason = fields.Char(string='Reason for cancelling', readonly=True, copy=False)
    voided_by = fields.Many2one('res.users', string='Cancelled by', readonly=True, copy=False)

    _transaction_unique = models.Constraint('UNIQUE(transaction_id)', 'This online payment is already recorded.')

    @api.constrains('amount', 'method')
    def _check_amount(self):
        for rec in self:
            if rec.method == 'refund':
                if rec.amount >= 0:
                    raise ValidationError("A refund must be less than 0.")
            elif rec.amount <= 0:
                raise ValidationError("A payment must be greater than 0.")

    def _label(self):
        return self.currency_id.format(self.amount)

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            ship = self.env['fleetops.shipment'].browse(vals.get('shipment_id'))
            if ship.status == 'cancelled' and not self.env.su:
                raise UserError("Payments cannot be recorded on a cancelled shipment.")
            if not self.env.su:
                if vals.get('method') in ('online', 'refund') or vals.get('transaction_id'):
                    raise UserError("Online payments are recorded automatically.")
                for name in ('state', 'void_reason', 'voided_by', 'recorded_by'):
                    vals.pop(name, None)
        recs = super().create(vals_list)
        methods = dict(self._fields['method'].selection)
        for rec in recs:
            rec.shipment_id.sudo().message_post(body='Payment of %s recorded (%s).' % (rec._label(), methods.get(rec.method)))
        return recs

    def write(self, vals):
        if not self.env.su and set(vals) - self.EDITABLE:
            raise UserError("A recorded payment cannot be changed. The owner can cancel it, then record it again.")
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_never(self):
        raise UserError("A recorded payment cannot be deleted. The owner can cancel it instead.")

    def _void(self, reason):
        if not self.env.user.has_group('fleetops.group_fleetops_owner'):
            raise AccessError("Only the company owner can cancel a recorded payment.")
        reason = (reason or '').strip()
        if not reason:
            raise UserError("Write why this payment is cancelled.")
        self.check_access('write')
        for rec in self:
            if rec.state == 'void':
                raise UserError("This payment is already cancelled.")
            if rec.sudo().transaction_id:
                raise UserError("An online payment cannot be cancelled here. Refund it with the payment provider.")
            rec.sudo().write({'state': 'void', 'void_reason': reason, 'voided_by': self.env.user.id})
            rec.shipment_id.sudo().message_post(body='Payment of %s was cancelled by %s. Reason: %s' % (
                rec._label(), self.env.user.name, reason))

    def action_open_void(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'name': 'Cancel payment', 'res_model': 'fleetops.payment.void',
                'view_mode': 'form', 'views': [(False, 'form')], 'target': 'new', 'context': {'default_payment_id': self.id}}


class FleetopsPaymentVoid(models.TransientModel):
    _name = 'fleetops.payment.void'
    _description = 'Cancel a Recorded Payment'

    payment_id = fields.Many2one('fleetops.payment', required=True)
    reason = fields.Char(required=True)

    def action_confirm(self):
        self.payment_id._void(self.reason)
        return {'type': 'ir.actions.act_window_close'}
