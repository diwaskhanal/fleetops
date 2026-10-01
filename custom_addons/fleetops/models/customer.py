from odoo import models, fields


class FleetopsCustomer(models.Model):
    _name = 'fleetops.customer'
    _description = 'Customer'
    _inherit = ['mail.thread']

    name = fields.Char(required=True, tracking=True)
    phone = fields.Char(tracking=True)
    email = fields.Char()
    address = fields.Char()
    user_id = fields.Many2one('res.users', string='Linked Login')
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)
    shipment_ids = fields.One2many('fleetops.shipment', 'customer_id', string='Shipments')
    shipment_count = fields.Integer(compute='_compute_shipment_count')

    def _compute_shipment_count(self):
        for rec in self:
            rec.shipment_count = len(rec.shipment_ids)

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
