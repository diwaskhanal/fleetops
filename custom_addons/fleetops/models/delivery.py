from odoo import api, fields, models


class FleetopsProofConfig(models.Model):
    _name = 'fleetops.proof.config'
    _description = 'Delivery Proof Settings'

    name = fields.Char(default='Delivery proof settings')
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)
    require_signature = fields.Boolean(string='Signature', default=True)
    require_photo = fields.Boolean(string='Photo of the delivered cargo', default=True)
    require_name = fields.Boolean(string='Recipient name', default=True)
    require_phone = fields.Boolean(string='Recipient phone number')
    require_barcode = fields.Boolean(string='Barcode / reference scan')
    overrun_cap_pct = fields.Float(string='Late charge cap (% of estimate)', default=20.0,
                                   help='A late delivery can add at most this percentage of the estimated cost.')
    overrun_grace_minutes = fields.Integer(string='Late grace period (minutes)', default=30,
                                           help='Deliveries this late or less are never charged.')

    @api.model
    def _for_company(self, company):
        rec = self.sudo().search([('company_id', '=', company.id)], limit=1)
        if not rec:
            rec = self.sudo().create({'company_id': company.id})
        return rec
