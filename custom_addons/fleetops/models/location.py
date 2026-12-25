import urllib.parse

from odoo import api, fields, models
from odoo.exceptions import ValidationError


class FleetopsLocation(models.Model):
    _name = 'fleetops.location'
    _description = 'Shipment Location'
    _order = 'name'

    name = fields.Char(required=True)
    address = fields.Char(help='Street, building or landmark. Shown to the driver.')
    contact_name = fields.Char(string='Contact person')
    contact_phone = fields.Char(string='Contact phone')
    lat = fields.Float(string='Latitude', digits=(10, 6))
    lng = fields.Float(string='Longitude', digits=(10, 6))
    has_position = fields.Boolean(compute='_compute_has_position', store=True, string='On the map')
    active = fields.Boolean(default=True)
    company_id = fields.Many2one('res.company', string='Company', default=lambda self: self.env.company, index=True,
                                 help='Places without a company are shared by all companies.')
    customer_id = fields.Many2one('fleetops.customer', string='Added by customer', ondelete='cascade', index=True,
                                  help='Only this customer and your staff can see and use this place.')

    @api.depends('lat', 'lng')
    def _compute_has_position(self):
        for rec in self:
            rec.has_position = bool(rec.lat or rec.lng)

    @api.constrains('lat', 'lng')
    def _check_position(self):
        for rec in self:
            if not (-90 <= rec.lat <= 90 and -180 <= rec.lng <= 180):
                raise ValidationError("%s: latitude is between -90 and 90, longitude between -180 and 180." % rec.name)

    def _maps_url(self):
        """Link that opens the driver's own map app."""
        self.ensure_one()
        if self.has_position:
            return 'https://www.google.com/maps/dir/?api=1&destination=%s,%s' % (self.lat, self.lng)
        return 'https://www.google.com/maps/search/?' + urllib.parse.urlencode(
            {'api': 1, 'query': ' '.join(filter(None, [self.name, self.address]))})

    @api.model
    def get_tiles(self):
        return self.env['fleetops.routing']._tiles()

    @api.model
    def _portal_domain(self, customer):
        """Places this customer may choose: shared ones, the company's, and their own."""
        return [('company_id', 'in', (False, customer.company_id.id)), ('customer_id', 'in', (False, customer.id))]
