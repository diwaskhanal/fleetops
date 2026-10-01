from odoo import models, fields, api
from odoo.exceptions import ValidationError, UserError
from odoo.tools import html_escape

import logging

_logger = logging.getLogger(__name__)

# (days before start, managers/owner only?)  -1 means "overdue"
REMINDER_STAGES = [(30, True), (7, False), (2, False), (0, False), (-1, False)]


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

    is_auto = fields.Boolean(string='Auto-scheduled', readonly=True, copy=False)
    reminders_sent = fields.Char(copy=False)
    part_ids = fields.Many2many('fleetops.vehicle.part', string='Parts to Replace')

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
            rec._apply_completion()
            rec.message_post(body="Maintenance completed.")

    def action_cancel(self):
        for rec in self:
            if rec.status not in ('planned', 'in_progress'):
                raise UserError("Only planned or in-progress maintenance can be cancelled.")
        for rec in self:
            rec.write({'status': 'cancelled'})
            rec._release_vehicle()
            rec.message_post(body="Maintenance cancelled.")


    def _apply_completion(self):
        today = fields.Date.context_today(self)
        for rec in self:
            vehicle = rec.vehicle_id.sudo()
            done_on = rec.end_date or today
            if rec.maintenance_type == 'preventive':
                vehicle.write({'last_service_date': done_on, 'last_service_km': vehicle.odometer_km})
            if rec.part_ids:
                rec.part_ids.sudo().write({'last_replaced_date': done_on,
                                           'last_replaced_km': vehicle.odometer_km})

    def _reminder_users(self, managers_only):
        self.ensure_one()
        company = self.vehicle_id.company_id
        users = self.env['res.users'].sudo().search([('share', '=', False)]).filtered(
            lambda u: u.has_group('fleetops.group_fleetops_manager') and company in u.company_ids)
        if not managers_only:
            driver_user = self.vehicle_id.driver_id.user_id
            if driver_user and not driver_user.share:
                users |= driver_user
        return users

    def _notify(self, days_left, managers_only):
        self.ensure_one()
        vehicle = self.vehicle_id
        if days_left < 0:
            when = 'was due on %s (%d day(s) overdue)' % (self.start_date, -days_left)
        elif days_left == 0:
            when = 'is due TODAY (%s)' % self.start_date
        elif days_left == 1:
            when = 'is due TOMORROW (%s)' % self.start_date
        else:
            when = 'is due in %d days, on %s' % (days_left, self.start_date)
        msg = "%s (%s): '%s' %s." % (vehicle.name, vehicle.license_plate or 'no plate', self.name, when)
        if self.part_ids:
            msg += ' Parts to replace: %s.' % ', '.join(self.part_ids.mapped('name'))
        summary = 'Maintenance reminder: %s' % vehicle.name
        users = self._reminder_users(managers_only)
        for user in users:
            self.activity_ids.filtered(
                lambda a: a.user_id == user and (a.summary or '').startswith('Maintenance reminder')).unlink()
            self.activity_schedule('mail.mail_activity_data_todo', date_deadline=fields.Date.context_today(self),
                                   summary=summary, note=html_escape(msg), user_id=user.id)
            try:
                self.env['bus.bus']._sendone(user.partner_id, 'simple_notification', {
                    'title': 'Maintenance reminder', 'message': msg, 'sticky': True, 'type': 'warning'})
            except Exception:
                _logger.exception('Could not push maintenance toast')
        self.message_post(
            body='Reminder sent to: %s. %s' % (', '.join(users.mapped('name')) or 'nobody', html_escape(msg)),
            subtype_xmlid='mail.mt_note')

    @api.model
    def _send_due_reminders(self, today=None):
        today = today or fields.Date.context_today(self)
        stages = dict(REMINDER_STAGES)
        jobs = self.sudo().search([('status', '=', 'planned'), ('start_date', '!=', False)])
        for job in jobs:
            days_left = (job.start_date - today).days
            sent = set(x for x in (job.reminders_sent or '').split(',') if x)
            pending = [d for d in stages if days_left <= d and str(d) not in sent]
            if not pending:
                continue
            target = min(pending)
            job.write({'reminders_sent': ','.join(sorted(sent | set(str(d) for d in pending)))})
            try:
                with self.env.cr.savepoint():
                    job._notify(days_left, stages[target])
            except Exception:
                _logger.exception('Maintenance reminder failed for job %s', job.id)
