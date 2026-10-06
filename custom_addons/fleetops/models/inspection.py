import logging
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.tools import html_escape

_logger = logging.getLogger(__name__)

DEFAULT_CHECKLIST = [
    ('Brakes', True),
    ('Tyres (condition and pressure)', True),
    ('Steering', True),
    ('Lights and indicators', False),
    ('Fuel level', False),
    ('Engine oil and coolant', False),
    ('Mirrors and windscreen', False),
    ('Documents (registration, licence)', False),
    ('Load secured', False),
]


class FleetopsChecklistItem(models.Model):
    _name = 'fleetops.checklist.item'
    _description = 'Pre-trip Checklist Item'
    _order = 'sequence, id'

    name = fields.Char(string='Item', required=True)
    sequence = fields.Integer(default=10)
    critical = fields.Boolean(string='Critical', help='A problem with a critical item blocks the trip until a manager decides.')
    active = fields.Boolean(default=True)
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)

    @api.model
    def _seed_defaults(self, company):
        if self.sudo().with_context(active_test=False).search_count([('company_id', '=', company.id)]):
            return
        self.sudo().create([
            {'name': name, 'critical': critical, 'sequence': (i + 1) * 10, 'company_id': company.id}
            for i, (name, critical) in enumerate(DEFAULT_CHECKLIST)
        ])


class ResCompany(models.Model):
    _inherit = 'res.company'

    @api.model_create_multi
    def create(self, vals_list):
        companies = super().create(vals_list)
        if 'fleetops.checklist.item' in self.env:
            for company in companies:
                self.env['fleetops.checklist.item']._seed_defaults(company)
        return companies


class FleetopsInspection(models.Model):
    _name = 'fleetops.inspection'
    _description = 'Pre-trip Inspection'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'id desc'

    name = fields.Char(compute='_compute_name', store=True)
    shipment_id = fields.Many2one('fleetops.shipment', required=True, ondelete='cascade', index=True)
    vehicle_id = fields.Many2one('fleetops.vehicle', required=True)
    driver_id = fields.Many2one('fleetops.driver')
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)
    date = fields.Datetime(default=fields.Datetime.now)
    odometer_km = fields.Float(string='Odometer (km)')
    result = fields.Selection([
        ('ok', 'All clear'),
        ('issues', 'Minor issues'),
        ('blocked', 'Critical problem'),
    ], required=True, default='ok', tracking=True)
    decision = fields.Selection([
        ('pending', 'Waiting for manager'),
        ('overridden', 'Overridden'),
        ('reassigned', 'Vehicle reassigned'),
    ], tracking=True)
    override_reason = fields.Char(string='Reason for override')
    decided_by = fields.Many2one('res.users', readonly=True)
    decided_at = fields.Datetime(readonly=True)
    line_ids = fields.One2many('fleetops.inspection.line', 'inspection_id', string='Checklist')
    issue_summary = fields.Char(compute='_compute_issue_summary')

    @api.depends('vehicle_id', 'date')
    def _compute_name(self):
        for rec in self:
            rec.name = 'Inspection - %s' % (rec.vehicle_id.name or '')

    @api.depends('line_ids.ok', 'line_ids.item_name')
    def _compute_issue_summary(self):
        for rec in self:
            rec.issue_summary = ', '.join(rec.line_ids.filtered(lambda l: not l.ok).mapped('item_name'))

    def _manager_users(self):
        self.ensure_one()
        return self.env['res.users'].sudo().search([('share', '=', False)]).filtered(
            lambda u: u.has_group('fleetops.group_fleetops_manager') and self.company_id in u.company_ids)

    def _alert_managers(self, urgent):
        self.ensure_one()
        vehicle = self.vehicle_id
        title = '%sPre-trip problem: %s' % ('URGENT - ' if urgent else '', vehicle.name)
        msg = '%s (%s), shipment %s, reported by %s: %s.' % (
            vehicle.name, vehicle.license_plate or 'no plate', self.shipment_id.name,
            self.driver_id.name or 'the driver', self.issue_summary or 'see the inspection')
        if urgent:
            msg += ' The trip is blocked until you override it or reassign the vehicle.'
        for user in self._manager_users():
            self.activity_schedule('mail.mail_activity_data_todo', date_deadline=fields.Date.context_today(self),
                                   summary=title, note=html_escape(msg), user_id=user.id)
            try:
                self.env['bus.bus']._sendone(user.partner_id, 'simple_notification', {
                    'title': title, 'message': msg, 'sticky': True, 'type': 'danger' if urgent else 'warning'})
            except Exception:
                _logger.exception('Could not push inspection alert')

    def _create_repair_job(self):
        self.ensure_one()
        today = fields.Date.context_today(self)
        return self.env['fleetops.maintenance'].sudo().create({
            'name': 'Repair - %s' % self.vehicle_id.name,
            'vehicle_id': self.vehicle_id.id,
            'maintenance_type': 'repair',
            'description': 'Reported in pre-trip inspection: %s' % (self.issue_summary or 'see inspection'),
            'start_date': today,
            'end_date': today + timedelta(days=1),
        })

    def _close_activities(self, feedback):
        for rec in self:
            rec.activity_ids.sudo().action_feedback(feedback=feedback)

    def action_override(self):
        self.ensure_one()
        if self.result != 'blocked' or self.decision != 'pending':
            raise UserError("There is nothing to override on this inspection.")
        if not (self.override_reason or '').strip():
            raise UserError("Write the reason for allowing this trip before you override.")
        self.write({'decision': 'overridden', 'decided_by': self.env.user.id, 'decided_at': fields.Datetime.now()})
        self._close_activities('Overridden by %s' % self.env.user.name)
        self.shipment_id.sudo().message_post(
            body='Manager %s allowed the trip despite the reported problem (%s). Reason: %s' % (
                html_escape(self.env.user.name), html_escape(self.issue_summary or ''), html_escape(self.override_reason)))

    def action_reassign(self):
        self.ensure_one()
        if self.result != 'blocked' or self.decision != 'pending':
            raise UserError("This inspection is not waiting for a decision.")
        vehicle = self.vehicle_id.sudo()
        if vehicle.status == 'available':
            vehicle.status = 'maintenance'
        self._create_repair_job()
        self.write({'decision': 'reassigned', 'decided_by': self.env.user.id, 'decided_at': fields.Datetime.now()})
        self._close_activities('Vehicle reassigned by %s' % self.env.user.name)
        self.shipment_id.sudo().message_post(
            body='Vehicle %s was taken out of service after a critical pre-trip problem. A repair job was opened. '
                 'Please assign another vehicle.' % html_escape(vehicle.name))
        return {
            'type': 'ir.actions.act_window', 'name': 'Shipment', 'res_model': 'fleetops.shipment',
            'res_id': self.shipment_id.id, 'views': [(False, 'form')], 'view_mode': 'form', 'target': 'current',
        }

    def action_create_repair_job(self):
        self.ensure_one()
        job = self._create_repair_job()
        return {
            'type': 'ir.actions.act_window', 'name': 'Repair job', 'res_model': 'fleetops.maintenance',
            'res_id': job.id, 'views': [(False, 'form')], 'view_mode': 'form', 'target': 'current',
        }


class FleetopsInspectionLine(models.Model):
    _name = 'fleetops.inspection.line'
    _description = 'Pre-trip Inspection Line'
    _order = 'id'

    inspection_id = fields.Many2one('fleetops.inspection', required=True, ondelete='cascade', index=True)
    item_name = fields.Char(required=True)
    critical = fields.Boolean()
    ok = fields.Boolean(default=True)
    note = fields.Char()
    photo = fields.Binary(attachment=True)
