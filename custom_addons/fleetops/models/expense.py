from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError


class FleetopsExpense(models.Model):
    _name = 'fleetops.expense'
    _description = 'Vehicle Cost'
    _inherit = ['mail.thread']
    _order = 'date desc, id desc'
    _check_company_auto = True

    name = fields.Char(compute='_compute_name')
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company, index=True)
    vehicle_id = fields.Many2one('fleetops.vehicle', required=True, check_company=True, index=True, ondelete='restrict')
    driver_id = fields.Many2one('fleetops.driver', check_company=True)
    shipment_id = fields.Many2one('fleetops.shipment', string='Trip', check_company=True, index=True)
    category = fields.Selection([
        ('fuel', 'Fuel'), ('toll', 'Toll'), ('parking', 'Parking'), ('repair', 'Repair on the road'),
        ('fine', 'Fine'), ('food', 'Driver allowance'), ('other', 'Other')], required=True, default='fuel')
    date = fields.Date(required=True, default=fields.Date.context_today)
    currency_id = fields.Many2one('res.currency', required=True,
                                  default=lambda self: self.env['fleetops.proof.config']._for_company(self.env.company).currency_id)
    amount = fields.Monetary(required=True, currency_field='currency_id', tracking=True)
    litres = fields.Float()
    odometer_km = fields.Float(string='Odometer (km)')
    receipt = fields.Binary(attachment=True)
    receipt_filename = fields.Char()
    note = fields.Char()
    state = fields.Selection([('submitted', 'To check'), ('approved', 'Approved'), ('rejected', 'Rejected')],
                             default='approved', required=True, tracking=True, index=True)

    @api.depends('category', 'vehicle_id')
    def _compute_name(self):
        names = dict(self._fields['category'].selection)
        for rec in self:
            rec.name = '%s, %s' % (names.get(rec.category, ''), rec.vehicle_id.name or '')

    @api.constrains('amount', 'litres', 'odometer_km')
    def _check_values(self):
        for rec in self:
            if rec.amount <= 0:
                raise ValidationError("The amount must be greater than 0.")
            if rec.litres < 0 or rec.odometer_km < 0:
                raise ValidationError("Litres and odometer cannot be negative.")

    def action_approve(self):
        self.write({'state': 'approved'})

    def action_reject(self):
        self.write({'state': 'rejected'})

    @api.ondelete(at_uninstall=False)
    def _unlink_only_rejected(self):
        if any(rec.state == 'approved' for rec in self):
            raise UserError("Reject an approved cost before you delete it.")
