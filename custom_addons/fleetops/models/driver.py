from odoo import models, fields, api

class FleetopsDriver(models.Model):
    _name = 'fleetops.driver'
    _description = 'Driver'

    name = fields.Char(required=True)
    license_number = fields.Char(required=True)
    phone = fields.Char()
    email = fields.Char()
    user_id = fields.Many2one('res.users', string='Linked Login')
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)
    vehicle_ids = fields.One2many('fleetops.vehicle', 'driver_id', string='Assigned Vehicles')
    shipment_ids = fields.One2many('fleetops.shipment', 'driver_id', string='Shipments')
    shipment_count = fields.Integer(compute='_compute_shipment_count')
    is_available = fields.Boolean(
        string='Available', compute='_compute_is_available', store=True,
        help="False if this driver currently has a confirmed or in-transit shipment.")

    def _compute_shipment_count(self):
        for rec in self:
            rec.shipment_count = len(rec.shipment_ids)

    @api.depends('shipment_ids.status')
    def _compute_is_available(self):
        for rec in self:
            busy = rec.shipment_ids.filtered(lambda s: s.status in ('confirmed', 'in_transit'))
            rec.is_available = not bool(busy)

    def action_view_shipments(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': 'Shipments',
            'res_model': 'fleetops.shipment',
            'view_mode': 'kanban,list,form',
            'domain': [('driver_id', '=', self.id)],
        }
