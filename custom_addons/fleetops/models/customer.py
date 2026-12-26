from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError


class FleetopsCustomer(models.Model):
    _name = 'fleetops.customer'
    _description = 'Customer'
    _inherit = ['mail.thread', 'mail.activity.mixin']

    name = fields.Char(required=True, tracking=True)
    phone = fields.Char(tracking=True)
    email = fields.Char()
    address = fields.Char()
    user_id = fields.Many2one('res.users', string='Linked Login')
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)
    shipment_ids = fields.One2many('fleetops.shipment', 'customer_id', string='Shipments')
    shipment_count = fields.Integer(compute='_compute_shipment_count', compute_sudo=True)

    def _compute_shipment_count(self):
        for rec in self:
            rec.shipment_count = len(rec.shipment_ids)

    @api.constrains('user_id', 'company_id')
    def _check_login_company(self):
        for rec in self.sudo():
            if not rec.user_id:
                continue
            if rec.company_id not in rec.user_id.company_ids:
                raise ValidationError("This login belongs to another company.")
            if self.sudo().search_count([('user_id', '=', rec.user_id.id), ('id', '!=', rec.id)]):
                raise ValidationError("This login is already linked to another customer.")

    def _personal_data(self):
        """Everything we hold about this customer, for the download on their account page."""
        self.ensure_one()
        rec = self.sudo()

        def when(value):
            return fields.Datetime.to_string(value) if value else None
        ships = self.env['fleetops.shipment'].sudo().search([('customer_id', '=', rec.id)])
        requests = self.env['fleetops.shipment.request'].sudo().search([('customer_id', '=', rec.id)])
        places = self.env['fleetops.location'].sudo().with_context(active_test=False).search([('customer_id', '=', rec.id)])
        return {
            'company': rec.company_id.name,
            'profile': {'name': rec.name, 'email': rec.email, 'phone': rec.phone, 'address': rec.address,
                        'login': rec.user_id.login, 'terms_accepted_at': when(rec.user_id.fleetops_terms_accepted_at)},
            'messages': [{'date': when(l.create_date), 'from': 'me' if l.author_id == rec.user_id else rec.company_id.name, 'text': l.body}
                         for l in self.env['fleetops.chat.line'].sudo().search([('chat_id.customer_id', '=', rec.id)])],
            'saved_places': [{'name': p.name, 'address': p.address, 'contact': p.contact_name, 'phone': p.contact_phone,
                              'latitude': p.lat, 'longitude': p.lng} for p in places],
            'requests': [{'reference': r.name, 'status': r.status, 'created': when(r.create_date), 'from': r.origin_id.name,
                          'to': r.destination_id.name, 'weight_kg': r.weight, 'notes': r.notes or None} for r in requests],
            'shipments': [{
                'reference': s.name, 'status': s.status, 'from': s.origin_id.name, 'to': s.destination_id.name,
                'planned_start': when(s.scheduled_start), 'delivered_at': when(s.pod_delivered_at),
                'received_by': s.pod_received_by or None, 'total': s.final_cost, 'currency': s.currency_id.name,
                'payments': [{'date': str(p.date), 'amount': p.amount, 'method': p.method, 'state': p.state} for p in s.payment_ids],
            } for s in ships],
        }

    def action_erase_personal_data(self):
        """Remove who the customer is. Shipments and amounts stay, because the books need them."""
        self.ensure_one()
        if not self.env.user.has_group('fleetops.group_fleetops_owner'):
            raise AccessError("Only the company owner can erase a customer's personal data.")
        self.check_access('write')
        rec = self.sudo()
        ships = self.env['fleetops.shipment'].sudo().search([('customer_id', '=', rec.id)])
        if ships.filtered(lambda s: s.status in ('draft', 'confirmed', 'in_transit')):
            raise UserError("This customer still has open shipments. Finish or cancel them first.")
        user = rec.user_id
        requests = self.env['fleetops.shipment.request'].sudo().search([('customer_id', '=', rec.id)])
        requests.filtered(lambda r: r.status == 'submitted').write({'status': 'cancelled'})
        requests.write({'notes': False})
        rec.message_ids.unlink()
        rec.write({'name': 'Erased customer %d' % rec.id, 'phone': False, 'email': False, 'address': False, 'user_id': False})
        rec.message_ids.unlink()   # the change log would repeat the old name and number
        ships.write({'pod_received_by': False, 'pod_photo': False})
        ships.stop_ids.write({'recipient_name': False, 'recipient_phone': False, 'signature': False, 'photo': False})
        ships.message_ids.unlink()
        self.env['fleetops.sms'].sudo().search([('shipment_id', 'in', ships.ids)]).unlink()
        self.env['fleetops.customer.invite'].sudo().search([('customer_id', '=', rec.id)]).unlink()
        self.env['fleetops.chat'].sudo().search([('customer_id', '=', rec.id)]).unlink()
        for number, place in enumerate(self.env['fleetops.location'].sudo().with_context(active_test=False).search(
                [('customer_id', '=', rec.id)]), 1):
            place.write({'name': 'Erased place %d' % number, 'address': False, 'contact_name': False, 'contact_phone': False,
                         'lat': 0, 'lng': 0, 'active': False})
        if user and user.share:
            user.write({'active': False, 'login': 'erased-%d' % user.id, 'name': 'Erased customer', 'email': False})
            user.partner_id.write({'name': 'Erased customer', 'email': False, 'phone': False, 'active': False})
            self.env['fleetops.notice'].sudo().search([('user_id', '=', user.id)]).unlink()
            user.partner_id.message_ids.unlink()   # Odoo notes the login name there
        return True

    def action_view_shipments(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': 'Shipments',
            'res_model': 'fleetops.shipment',
            'view_mode': 'kanban,list,form',
            'domain': [('customer_id', '=', self.id)],
        }

    def action_send_invitation(self):
        self.ensure_one()
        invite = self.env['fleetops.customer.invite'].create({
            'name': self.name,
            'email': self.email,
            'company_id': self.company_id.id,
        })
        return {
            'type': 'ir.actions.act_window',
            'name': 'Customer Invitation',
            'res_model': 'fleetops.customer.invite',
            'res_id': invite.id,
            'views': [(False, 'form')],
            'view_mode': 'form',
            'target': 'current',
        }
