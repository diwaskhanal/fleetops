from odoo import models, fields, api
from odoo.exceptions import ValidationError


class FleetopsTeamInvite(models.TransientModel):
    _name = 'fleetops.team.invite'
    _description = 'Invite Team Member'

    name = fields.Char(required=True)
    email = fields.Char(required=True, string='Email (login)')
    password = fields.Char(required=True)
    fleetops_role = fields.Selection([
        ('driver', 'Driver'),
        ('manager', 'Fleet Manager'),
        ('owner', 'Company Owner'),
    ], required=True, default='driver', string='Role')

    def action_create_user(self):
        self.ensure_one()
        if self.env['res.users'].sudo().search([('login', '=', self.email)]):
            raise ValidationError(f"A user with email {self.email} already exists.")
        company = self.env.company
        user = self.env['res.users'].sudo().create({
            'name': self.name,
            'login': self.email,
            'email': self.email,
            'password': self.password,
            'company_id': company.id,
            'company_ids': [(4, company.id)],
        })
        user.fleetops_role = self.fleetops_role
        return {'type': 'ir.actions.act_window_close'}
