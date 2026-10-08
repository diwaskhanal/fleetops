from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import html_escape


class FleetopsPayment(models.Model):
    _name = 'fleetops.payment'
    _description = 'Shipment Payment'
    _order = 'date desc, id desc'

    shipment_id = fields.Many2one('fleetops.shipment', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one('res.company', related='shipment_id.company_id', store=True, index=True)
    currency_id = fields.Many2one('res.currency', related='shipment_id.currency_id')
    amount = fields.Monetary(required=True, currency_field='currency_id')
    method = fields.Selection([('cash', 'Cash'), ('bank', 'Bank transfer'), ('wallet', 'Mobile wallet'),
                               ('cheque', 'Cheque'), ('other', 'Other')], required=True, default='cash')
    reference = fields.Char()
    date = fields.Date(default=fields.Date.context_today, required=True)
    note = fields.Char()
    recorded_by = fields.Many2one('res.users', default=lambda self: self.env.user, readonly=True)

    @api.constrains('amount')
    def _check_amount(self):
        for rec in self:
            if rec.amount <= 0:
                raise ValidationError("A payment must be greater than 0.")

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            ship = self.env['fleetops.shipment'].browse(vals.get('shipment_id'))
            if ship.status == 'cancelled':
                raise UserError("Payments cannot be recorded on a cancelled shipment.")
        recs = super().create(vals_list)
        methods = dict(self._fields['method'].selection)
        for rec in recs:
            rec.shipment_id.sudo().message_post(body='Payment of %s %s recorded (%s).' % (
                '{:,.2f}'.format(rec.amount), html_escape(rec.currency_id.name or ''), methods.get(rec.method)))
        return recs

    def unlink(self):
        if not self.env.su and not self.env.user.has_group('fleetops.group_fleetops_owner'):
            raise UserError("Only the company owner can delete a recorded payment.")
        for rec in self:
            rec.shipment_id.sudo().message_post(body='Payment of %s was deleted by %s.' % (
                '{:,.2f}'.format(rec.amount), html_escape(self.env.user.name)))
        return super().unlink()
