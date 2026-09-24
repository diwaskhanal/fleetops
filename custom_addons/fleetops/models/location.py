from odoo import models, fields

class FleetopsLocation(models.Model):
    _name = 'fleetops.location'
    _description = 'Shipment Location'
    _order = 'name'

    name = fields.Char(required=True)
