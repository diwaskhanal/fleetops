from odoo import models, fields, api
from odoo.exceptions import ValidationError


class FleetopsShipmentRequestApprove(models.TransientModel):
    _name = 'fleetops.shipment.request.approve'
    _description = 'Assign Vehicle and Driver to Approve a Shipment Request'

    request_id = fields.Many2one('fleetops.shipment.request', required=True)
    vehicle_type = fields.Selection(related='request_id.vehicle_type')
    vehicle_id = fields.Many2one(
        'fleetops.vehicle', string='Vehicle', required=True,
        domain="[('vehicle_type', '=', vehicle_type), ('status', '=', 'available')]")
    driver_id = fields.Many2one('fleetops.driver', string='Driver', required=True, domain="[('is_available', '=', True)]")

    @api.onchange('vehicle_id')
    def _onchange_vehicle_id(self):
        if self.vehicle_id and self.vehicle_id.driver_id:
            self.driver_id = self.vehicle_id.driver_id

    def action_confirm(self):
        self.ensure_one()
        req = self.request_id
        if self.vehicle_id.max_weight_capacity and req.weight > self.vehicle_id.max_weight_capacity:
            raise ValidationError(
                f"{self.vehicle_id.name}'s max capacity is {self.vehicle_id.max_weight_capacity} kg, "
                f"below the requested {req.weight} kg. Pick a different vehicle.")
        shipment = self.env['fleetops.shipment'].create({
            'customer_id': req.customer_id.id,
            'vehicle_id': self.vehicle_id.id,
            'driver_id': self.driver_id.id,
            'origin_id': req.origin_id.id,
            'destination_id': req.destination_id.id,
            'weight': req.weight,
            'distance_km': req.distance_km,
            'booked_days': req.booked_days,
            'extra_hours': req.extra_hours,
        })
        req.write({'status': 'approved', 'shipment_id': shipment.id})
        return {
            'type': 'ir.actions.act_window',
            'name': 'Shipment',
            'res_model': 'fleetops.shipment',
            'res_id': shipment.id,
            'view_mode': 'form',
        }
