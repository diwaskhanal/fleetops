from odoo import models, fields, api
from odoo.exceptions import ValidationError


class FleetopsShipmentRequestApprove(models.TransientModel):
    _name = 'fleetops.shipment.request.approve'
    _description = 'Assign Vehicle and Driver to Approve a Shipment Request'

    request_id = fields.Many2one('fleetops.shipment.request', required=True)
    vehicle_type = fields.Selection(related='request_id.vehicle_type')
    vehicle_locked = fields.Boolean(compute='_compute_vehicle_locked')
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

    @api.depends('request_id.preferred_vehicle_id')
    def _compute_vehicle_locked(self):
        for rec in self:
            rec.vehicle_locked = bool(rec.request_id.preferred_vehicle_id)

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
        if req.preferred_vehicle_id and self.vehicle_id != req.preferred_vehicle_id:
            raise ValidationError(
                f"The customer asked for {req.preferred_vehicle_id.name}. It has to be that vehicle. "
                "If it is not possible, reject the request or contact the customer.")
        if self.vehicle_id.max_weight_capacity and req.weight > self.vehicle_id.max_weight_capacity:
            raise ValidationError(
                f"{self.vehicle_id.name}'s max capacity is {self.vehicle_id.max_weight_capacity} kg, "
                f"below the requested {req.weight} kg. Pick a different vehicle.")
        if self.vehicle_id not in self.available_vehicle_ids:
            raise ValidationError(f"{self.vehicle_id.name} is no longer free for this window.")
        if self.driver_id not in self.available_driver_ids:
            raise ValidationError(f"{self.driver_id.name} is no longer free for this window.")
        if req.status != 'submitted':
            raise ValidationError("This request was already handled.")
        # Two managers approving the same request at once: the second one waits here, then stops above.
        self.env.cr.execute('UPDATE fleetops_shipment_request SET approve_count = COALESCE(approve_count, 0) + 1 WHERE id = %s', [req.id])
        ordered = req.stop_ids.sorted(lambda s: (s.sequence, s.id))
        shipment = self.env['fleetops.shipment'].create({
            'company_id': req.company_id.id,
            'customer_id': req.customer_id.id,
            'vehicle_id': self.vehicle_id.id,
            'driver_id': self.driver_id.id,
            'origin_id': req.origin_id.id,
            'destination_id': req.destination_id.id,
            'weight': req.weight,
            'distance_km': req.distance_km,
            'route_line': req.route_line,
            'route_source': req.route_source,
            'scheduled_start': req.scheduled_start,
            'expected_delivery': req.expected_delivery,
            'stop_ids': [(0, 0, {
                'sequence': s.sequence, 'kind': s.kind, 'location_id': s.location_id.id,
                'weight': s.weight, 'boxes': s.boxes, 'leg_km': s.leg_km, 'note': s.note,
                'from_no': (list(ordered.ids).index(s.pickup_id.id) + 1) if (s.pickup_id and s.pickup_id.id in ordered.ids) else 0,
            }) for s in ordered],
        })
        req.write({'status': 'approved', 'shipment_id': shipment.id})
        return {
            'type': 'ir.actions.act_window',
            'name': 'Shipment',
            'res_model': 'fleetops.shipment',
            'res_id': shipment.id,
            'view_mode': 'form',
        }
