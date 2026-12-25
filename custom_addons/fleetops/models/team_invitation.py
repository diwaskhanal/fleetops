import uuid
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import ValidationError


class FleetopsTeamInvitation(models.Model):
    _name = 'fleetops.team.invitation'
    _description = 'Team Invitation'
    _order = 'create_date desc'

    name = fields.Char(string='Invitee Name', help='Optional. Pre-fills the signup form.')
    email = fields.Char(string='Invitee Email', required=True, help='The invitee must sign up with this email.')
    fleetops_role = fields.Selection([
        ('driver', 'Driver'),
        ('marketing', 'Marketing'),
        ('manager', 'Fleet Manager'),
        ('owner', 'Company Owner'),
    ], string='Role', required=True, default='driver')
    company_id = fields.Many2one('res.company', required=True, readonly=True, default=lambda self: self.env.company)
    token = fields.Char(readonly=True, copy=False, index=True, default=lambda self: uuid.uuid4().hex)
    expires_at = fields.Datetime(string='Expires', default=lambda self: fields.Datetime.now() + timedelta(days=7))
    state = fields.Selection([('pending', 'Pending'), ('used', 'Accepted')], default='pending', readonly=True)
    user_id = fields.Many2one('res.users', string='Created User', readonly=True)
    link = fields.Char(string='Invitation Link', compute='_compute_link')

    @api.depends('token')
    def _compute_link(self):
        base = self.env['ir.config_parameter'].sudo().get_param('web.base.url', '')
        for rec in self:
            rec.link = '%s/fleet/team/join/%s' % (base, rec.token) if rec.token else False

    @api.constrains('email')
    def _check_email_unused(self):
        for rec in self:
            if rec.state == 'pending' and rec.email:
                exists = self.env['res.users'].sudo().with_context(active_test=False).search_count(
                    [('login', '=', rec.email.strip())])
                if exists:
                    raise ValidationError("A user with email %s already exists." % rec.email)
