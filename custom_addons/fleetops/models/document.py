from odoo import api, fields, models
from odoo.exceptions import ValidationError
from odoo.tools import format_date, html_escape

REMIND_AT = (30, 7, 0)   # days before the document runs out


class FleetopsDocument(models.Model):
    _name = 'fleetops.document'
    _description = 'Vehicle or Driver Document'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'expiry_date, id'
    _check_company_auto = True

    name = fields.Char(compute='_compute_name', store=True)
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company, index=True)
    doc_type = fields.Selection([
        ('registration', 'Registration (bluebook)'), ('insurance', 'Insurance'), ('permit', 'Route permit'),
        ('pollution', 'Pollution check'), ('fitness', 'Fitness certificate'), ('licence', 'Driving licence'),
        ('contract', 'Contract'), ('other', 'Other')], string='Type', required=True, default='insurance')
    vehicle_id = fields.Many2one('fleetops.vehicle', check_company=True, ondelete='cascade', index=True)
    driver_id = fields.Many2one('fleetops.driver', check_company=True, ondelete='cascade', index=True)
    number = fields.Char()
    issue_date = fields.Date(string='Issued on')
    expiry_date = fields.Date(string='Valid until', tracking=True, index=True)
    file = fields.Binary(attachment=True)
    filename = fields.Char()
    note = fields.Char()
    days_left = fields.Integer(compute='_compute_days_left')
    status = fields.Selection([('valid', 'Valid'), ('soon', 'Runs out soon'), ('expired', 'Expired')], compute='_compute_days_left')
    reminded_at = fields.Integer(default=-1, copy=False)

    @api.depends('doc_type', 'vehicle_id.name', 'driver_id.name')
    def _compute_name(self):
        types = dict(self._fields['doc_type'].selection)
        for rec in self:
            rec.name = '%s, %s' % (types.get(rec.doc_type, ''), rec.vehicle_id.name or rec.driver_id.name or '')

    @api.depends('expiry_date')
    def _compute_days_left(self):
        today = fields.Date.context_today(self)
        for rec in self:
            rec.days_left = (rec.expiry_date - today).days if rec.expiry_date else 0
            if not rec.expiry_date or rec.days_left > REMIND_AT[0]:
                rec.status = 'valid'
            else:
                rec.status = 'soon' if rec.days_left >= 0 else 'expired'

    @api.constrains('vehicle_id', 'driver_id', 'issue_date', 'expiry_date')
    def _check_values(self):
        for rec in self:
            if bool(rec.vehicle_id) == bool(rec.driver_id):
                raise ValidationError("Choose either a vehicle or a driver for this document.")
            if rec.issue_date and rec.expiry_date and rec.expiry_date < rec.issue_date:
                raise ValidationError("A document cannot run out before it was issued.")

    def write(self, vals):
        if 'expiry_date' in vals:
            vals = dict(vals, reminded_at=-1)
            self.sudo().activity_ids.filtered(lambda a: (a.summary or '').startswith('Document')).unlink()
        return super().write(vals)

    @api.model
    def _cron_remind(self, today=None):
        today = today or fields.Date.context_today(self)
        for doc in self.sudo().search([('expiry_date', '!=', False)]):
            left = (doc.expiry_date - today).days
            step = next((s for s in sorted(REMIND_AT) if left <= s), None)
            if step is None or (doc.reminded_at != -1 and step >= doc.reminded_at):
                continue
            doc.reminded_at = step
            when = '%s on %s' % ('ran out' if left < 0 else 'runs out', format_date(self.env, doc.expiry_date, date_format='d MMM yyyy'))
            for user in doc.company_id._fleet_managers():
                doc.activity_schedule('mail.mail_activity_data_todo', date_deadline=max(today, doc.expiry_date),
                                      summary='Document %s' % when, note=html_escape(doc.name), user_id=user.id)


class ResCompany(models.Model):
    _inherit = 'res.company'

    def _fleet_managers(self):
        """Managers and owners who work for this company."""
        self.ensure_one()
        return self.env['res.users'].sudo().search([('share', '=', False), ('company_ids', 'in', self.id)]).filtered(
            lambda u: u.has_group('fleetops.group_fleetops_manager'))
