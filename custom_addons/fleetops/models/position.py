from odoo import api, fields, models


class FleetopsVehiclePosition(models.Model):
    _name = 'fleetops.vehicle.position'
    _description = 'Vehicle Position (route history)'
    _order = 'recorded_at desc, id desc'

    vehicle_id = fields.Many2one('fleetops.vehicle', required=True, ondelete='cascade', index=True)
    shipment_id = fields.Many2one('fleetops.shipment', ondelete='set null', index=True)
    company_id = fields.Many2one('res.company', related='vehicle_id.company_id', store=True, index=True)
    lat = fields.Float(string='Latitude', digits=(10, 6))
    lng = fields.Float(string='Longitude', digits=(10, 6))
    recorded_at = fields.Datetime(default=fields.Datetime.now, index=True)
    source = fields.Selection([('phone', 'Driver phone'), ('tracker', 'GPS tracker')], default='phone')
    map_url = fields.Char(compute='_compute_map_url')

    @api.depends('lat', 'lng')
    def _compute_map_url(self):
        for rec in self:
            rec.map_url = 'https://www.openstreetmap.org/?mlat=%.6f&mlon=%.6f#map=16/%.6f/%.6f' % (rec.lat, rec.lng, rec.lat, rec.lng)

    @api.model
    def _cron_purge(self):
        for cfg in self.env['fleetops.proof.config'].sudo().search([]):
            cutoff = fields.Datetime.subtract(fields.Datetime.now(), days=cfg.route_history_days or 30)
            self.sudo().search([('company_id', '=', cfg.company_id.id), ('recorded_at', '<', cutoff)]).unlink()
