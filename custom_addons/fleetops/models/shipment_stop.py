from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

MAX_STOPS = 10
LOCKED_SHIPMENT = ('in_transit', 'delivered', 'cancelled')


class FleetopsStopMixin(models.AbstractModel):
    _name = 'fleetops.stop.mixin'
    _description = 'Multi-stop route helpers'

    def _validate_stops(self):
        for rec in self:
            stops = rec.stop_ids.sorted(lambda s: (s.sequence, s.id))
            if not stops:
                continue
            if len(stops) > MAX_STOPS:
                raise ValidationError("A route can have at most %d stops." % MAX_STOPS)
            if len(stops) < 2:
                raise ValidationError("Add at least one pickup and one drop-off.")
            if stops[0].kind != 'pickup':
                raise ValidationError("The first stop must be a pickup.")
            if stops[-1].kind != 'dropoff':
                raise ValidationError("The last stop must be a drop-off.")
            running = 0.0
            for i, s in enumerate(stops):
                label = "Stop %d (%s)" % (i + 1, s.location_id.name)
                if s.weight <= 0:
                    raise ValidationError("%s: weight must be greater than 0 kg." % label)
                if s.boxes < 0 or s.leg_km < 0:
                    raise ValidationError("%s: boxes and distance cannot be negative." % label)
                if i > 0 and s.location_id == stops[i - 1].location_id:
                    raise ValidationError("%s is the same location as the previous stop." % label)
                running += s.weight if s.kind == 'pickup' else -s.weight
                if running < -0.01:
                    raise ValidationError("%s drops off more than the vehicle is carrying at that point." % label)
            if abs(running) > 0.01:
                raise ValidationError(
                    "Total picked up and total dropped off must be equal (difference: %.2f kg)." % abs(running))

    def _sync_from_stops(self):
        for rec in self.sudo():
            stops = rec.stop_ids.sorted(lambda s: (s.sequence, s.id))
            if not stops:
                continue
            pickups = stops.filtered(lambda s: s.kind == 'pickup')
            new = {
                'origin_id': stops[0].location_id.id,
                'destination_id': stops[-1].location_id.id,
                'weight': sum(pickups.mapped('weight')),
                'distance_km': sum(stops[1:].mapped('leg_km')),
            }
            cur = {'origin_id': rec.origin_id.id, 'destination_id': rec.destination_id.id,
                   'weight': rec.weight, 'distance_km': rec.distance_km}
            diff = {k: v for k, v in new.items() if cur[k] != v}
            if diff:
                rec.write(diff)

    @api.onchange('stop_ids')
    def _onchange_stop_ids(self):
        for rec in self:
            stops = rec.stop_ids.sorted(key=lambda s: s.sequence)
            if not stops:
                continue
            pickups = stops.filtered(lambda s: s.kind == 'pickup')
            rec.origin_id = stops[0].location_id
            rec.destination_id = stops[-1].location_id
            rec.weight = sum(pickups.mapped('weight'))
            rec.distance_km = sum(stops[1:].mapped('leg_km'))


class FleetopsStop(models.Model):
    _name = 'fleetops.stop'
    _description = 'Pickup / Drop-off Stop'
    _order = 'sequence, id'

    shipment_id = fields.Many2one('fleetops.shipment', ondelete='cascade', index=True)
    request_id = fields.Many2one('fleetops.shipment.request', ondelete='cascade', index=True)
    company_id = fields.Many2one('res.company', compute='_compute_company', store=True)
    sequence = fields.Integer(default=10)
    kind = fields.Selection([('pickup', 'Pickup'), ('dropoff', 'Drop-off')], required=True, default='pickup')
    location_id = fields.Many2one('fleetops.location', string='Location', required=True)
    weight = fields.Float(string='Weight (kg)')
    boxes = fields.Integer(string='Boxes')
    leg_km = fields.Float(string='Distance from previous stop (km)')
    note = fields.Char(string='Note')

    @api.depends('shipment_id.company_id', 'request_id.company_id')
    def _compute_company(self):
        for rec in self:
            rec.company_id = rec.shipment_id.company_id or rec.request_id.company_id

    def _check_parents_editable(self):
        if self.env.su:
            return
        for rec in self:
            if rec.shipment_id and rec.shipment_id.status in LOCKED_SHIPMENT:
                raise UserError("Stops cannot be changed once the shipment is %s." % rec.shipment_id.status.replace('_', ' '))
            if rec.request_id and rec.request_id.status != 'submitted':
                raise UserError("Stops cannot be changed after the request is %s." % rec.request_id.status)

    def _sync_parents(self):
        self.mapped('shipment_id')._sync_from_stops()
        self.mapped('request_id')._sync_from_stops()

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            for vals in vals_list:
                if vals.get('shipment_id'):
                    sh = self.env['fleetops.shipment'].browse(vals['shipment_id'])
                    if sh.status in LOCKED_SHIPMENT:
                        raise UserError("Stops cannot be added once the shipment is %s." % sh.status.replace('_', ' '))
                if vals.get('request_id'):
                    rq = self.env['fleetops.shipment.request'].browse(vals['request_id'])
                    if rq.status != 'submitted':
                        raise UserError("Stops cannot be added after the request is %s." % rq.status)
        recs = super().create(vals_list)
        recs._sync_parents()
        return recs

    def write(self, vals):
        self._check_parents_editable()
        res = super().write(vals)
        self._sync_parents()
        return res

    def unlink(self):
        self._check_parents_editable()
        shipments, requests = self.mapped('shipment_id'), self.mapped('request_id')
        res = super().unlink()
        shipments._sync_from_stops()
        requests._sync_from_stops()
        return res
