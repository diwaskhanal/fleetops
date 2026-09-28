import uuid
from datetime import timedelta

from odoo import api, fields, models


class FleetopsCustomerInvite(models.Model):
    _name = 'fleetops.customer.invite'
    _description = 'Customer Invitation'
    _order = 'create_date desc'

    name = fields.Char(string='Invitee Name', help='Optional. Pre-fills the signup form.')
    email = fields.Char(string='Invitee Email', help='Optional. If set, the customer must sign up with this email.')
    company_id = fields.Many2one('res.company', required=True, readonly=True, default=lambda self: self.env.company)
    token = fields.Char(readonly=True, copy=False, index=True, default=lambda self: uuid.uuid4().hex)
    expires_at = fields.Datetime(string='Expires', default=lambda self: fields.Datetime.now() + timedelta(days=7))
    state = fields.Selection([('pending', 'Pending'), ('used', 'Used')], default='pending', readonly=True)
    customer_id = fields.Many2one('fleetops.customer', string='Customer', readonly=True)
    link = fields.Char(string='Invitation Link', compute='_compute_link')

    @api.depends('token')
    def _compute_link(self):
        base = self.env['ir.config_parameter'].sudo().get_param('web.base.url', '')
        for rec in self:
            rec.link = '%s/fleet/customer/join/%s' % (base, rec.token) if rec.token else False
