from odoo import models, fields, api
from odoo.exceptions import ValidationError, UserError


class FleetopsMaintenance(models.Model):
    _name = 'fleetops.maintenance'
    _description = 'Vehicle Maintenance'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'start_date desc, id desc'

    name = fields.Char(string='Title', required=True, tracking=True)
    vehicle_id = fields.Many2one('fleetops.vehicle', string='Vehicle', required=True, tracking=True)
    company_id = fields.Many2one('res.company', related='vehicle_id.company_id', store=True, readonly=True)
    maintenance_type = fields.Selection([
        ('preventive', 'Preventive Service'),
        ('repair', 'Repair'),
        ('inspection', 'Inspection'),
    ], string='Type', required=True, default='preventive', tracking=True)
    description = fields.Text(string='Reason / Work Details', required=True)
    start_date = fields.Date(string='Start Date', tracking=True)
    end_date = fields.Date(string='End Date', tracking=True)
    currency_id = fields.Many2one('res.currency', default=lambda self: self.env.ref('base.NPR', raise_if_not_found=False) or self.env.company.currency_id)
    cost = fields.Monetary(string='Cost', currency_field='currency_id', tracking=True)
    status = fields.Selection([
        ('planned', 'Planned'),
        ('in_progress', 'In Progress'),
        ('done', 'Done'),
        ('cancelled', 'Cancelled'),
    ], default='planned', required=True, tracking=True)

    @api.constrains('start_date', 'end_date')
    def _check_dates(self):
        for rec in self:
            if rec.start_date and rec.end_date and rec.end_date < rec.start_date:
                raise ValidationError("End date cannot be before the start date.")

    @api.constrains('cost')
    def _check_cost(self):
        for rec in self:
            if rec.cost < 0:
                raise ValidationError("Cost cannot be negative.")

    def _release_vehicle(self):
        """Set the vehicle back to available, unless another maintenance is still open on it."""
        for rec in self:
            vehicle = rec.vehicle_id
            if vehicle.status != 'maintenance':
                continue
            still_open = self.search_count([
                ('vehicle_id', '=', vehicle.id),
                ('status', '=', 'in_progress'),
            ])
            if not still_open:
                vehicle.status = 'available'

    def action_start(self):
        for rec in self:
            if rec.status != 'planned':
                raise UserError("Only planned maintenance can be started.")
            if rec.vehicle_id.status == 'in_transit':
                raise UserError(f"{rec.vehicle_id.name} is in transit. Finish its shipment before starting maintenance.")
        for rec in self:
            rec.write({
                'status': 'in_progress',
                'start_date': rec.start_date or fields.Date.context_today(rec),
            })
            rec.vehicle_id.status = 'maintenance'
            rec.message_post(body="Maintenance started. Vehicle is now in maintenance.")

    def action_done(self):
        for rec in self:
            if rec.status != 'in_progress':
                raise UserError("Only maintenance in progress can be marked done.")
        for rec in self:
            rec.write({
                'status': 'done',
                'end_date': rec.end_date or fields.Date.context_today(rec),
            })
            rec._release_vehicle()
            rec.message_post(body="Maintenance completed.")

    def action_cancel(self):
        for rec in self:
            if rec.status not in ('planned', 'in_progress'):
                raise UserError("Only planned or in-progress maintenance can be cancelled.")
        for rec in self:
            rec.write({'status': 'cancelled'})
            rec._release_vehicle()
            rec.message_post(body="Maintenance cancelled.")
