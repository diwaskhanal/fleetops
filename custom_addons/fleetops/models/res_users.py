from odoo import models, fields
from odoo.exceptions import AccessError


class ResUsers(models.Model):
    _inherit = 'res.users'

    fleetops_role = fields.Selection([
        ('driver', 'Driver'),
        ('manager', 'Fleet Manager'),
        ('owner', 'Company Owner'),
    ], string='Fleet Ops Role', compute='_compute_fleetops_role', inverse='_inverse_fleetops_role', store=False)

    def _compute_fleetops_role(self):
        driver = self.env.ref('fleetops.group_fleetops_driver')
        manager = self.env.ref('fleetops.group_fleetops_manager')
        owner = self.env.ref('fleetops.group_fleetops_owner')
        for u in self:
            if owner in u.group_ids:
                u.fleetops_role = 'owner'
            elif manager in u.group_ids:
                u.fleetops_role = 'manager'
            elif driver in u.group_ids:
                u.fleetops_role = 'driver'
            else:
                u.fleetops_role = False

    def _inverse_fleetops_role(self):
        if not self.env.user.has_group('fleetops.group_fleetops_owner'):
            raise AccessError("Only a Company Owner can change Fleet Ops roles.")
        driver = self.env.ref('fleetops.group_fleetops_driver')
        manager = self.env.ref('fleetops.group_fleetops_manager')
        owner = self.env.ref('fleetops.group_fleetops_owner')
        for u in self:
            role = u.fleetops_role
            u.sudo().write({'group_ids': [(3, driver.id), (3, manager.id), (3, owner.id)]})
            if role == 'driver':
                u.sudo().write({'group_ids': [(4, driver.id)]})
            elif role == 'manager':
                u.sudo().write({'group_ids': [(4, manager.id)]})
            elif role == 'owner':
                u.sudo().write({'group_ids': [(4, owner.id)]})
