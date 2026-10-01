from odoo import models, fields, api
from odoo.exceptions import ValidationError


class FleetopsShipmentRequestApprove(models.TransientModel):
    _name = 'fleetops.shipment.request.approve'
    _description = 'Assign Vehicle and Driver to Approve a Shipment Request'

    request_id = fields.Many2one('fleetops.shipment.request', required=True)
    vehicle_type = fields.Selection(related='request_id.vehicle_type')
    available_vehicle_ids = fields.Many2many('fleetops.vehicle', compute='_compute_availability')
    available_driver_ids = fields.Many2many('fleetops.driver', compute='_compute_availability')
    vehicle_id = fields.Many2one(
        'fleetops.vehicle', string='Vehicle', required=True,
        domain="[('id', 'in', available_vehicle_ids)]",
        help="Only vehicles free for the request's whole window are listed.")
    driver_id = fields.Many2one(
        'fleetops.driver', string='Driver', required=True,
        domain="[('id', 'in', available_driver_ids)]",
        help="Only drivers qualified and free for the whole window are listed.")

    @api.depends('request_id')
    def _compute_availability(self):
        for rec in self:
            req = rec.request_id
            if not req or not req.scheduled_start or not req.expected_delivery:
                rec.available_vehicle_ids = False
                rec.available_driver_ids = False
                continue
            rec.available_vehicle_ids = req._get_available_vehicles(
                req.vehicle_type, req.scheduled_start, req.expected_delivery, req.company_id)
            rec.available_driver_ids = req._get_available_drivers(
                req.vehicle_type, req.scheduled_start, req.expected_delivery, req.company_id)

    @api.onchange('vehicle_id')
    def _onchange_vehicle_id(self):
        if not self.vehicle_id:
            return
        if self.vehicle_id.driver_id and self.vehicle_id.driver_id in self.available_driver_ids:
            self.driver_id = self.vehicle_id.driver_id
        elif self.available_driver_ids:
            self.driver_id = self.available_driver_ids[:1]
        else:
            self.driver_id = False

    def action_confirm(self):
        self.ensure_one()
        req = self.request_id
        if self.vehicle_id.max_weight_capacity and req.weight > self.vehicle_id.max_weight_capacity:
            raise ValidationError(
                f"{self.vehicle_id.name}'s max capacity is {self.vehicle_id.max_weight_capacity} kg, "
                f"below the requested {req.weight} kg. Pick a different vehicle.")
        if self.vehicle_id not in self.available_vehicle_ids:
            raise ValidationError(f"{self.vehicle_id.name} is no longer free for this window.")
        if self.driver_id not in self.available_driver_ids:
            raise ValidationError(f"{self.driver_id.name} is no longer free for this window.")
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
            'scheduled_start': req.scheduled_start,
            'expected_delivery': req.expected_delivery,
            'stop_ids': [(0, 0, {
                'sequence': s.sequence, 'kind': s.kind, 'location_id': s.location_id.id,
                'weight': s.weight, 'boxes': s.boxes, 'leg_km': s.leg_km, 'note': s.note,
            }) for s in req.stop_ids.sorted(lambda s: (s.sequence, s.id))],
        })
        req.write({'status': 'approved', 'shipment_id': shipment.id})
        return {
            'type': 'ir.actions.act_window',
            'name': 'Shipment',
            'res_model': 'fleetops.shipment',
            'res_id': shipment.id,
            'view_mode': 'form',
        }
