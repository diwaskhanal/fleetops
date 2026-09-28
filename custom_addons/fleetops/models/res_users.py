from odoo import models, fields
from odoo.exceptions import AccessError, UserError


class ResUsers(models.Model):
    _inherit = 'res.users'

    fleetops_role = fields.Selection([
        ('driver', 'Driver'),
        ('manager', 'Fleet Manager'),
        ('owner', 'Company Owner'),
        ('customer', 'Customer'),
    ], string='Fleet Ops Role', compute='_compute_fleetops_role',
        inverse='_inverse_fleetops_role', search='_search_fleetops_role', store=False)

    def _get_fleetops_role(self):
        self.ensure_one()
        driver = self.env.ref('fleetops.group_fleetops_driver')
        manager = self.env.ref('fleetops.group_fleetops_manager')
        owner = self.env.ref('fleetops.group_fleetops_owner')
        if owner in self.group_ids:
            return 'owner'
        if manager in self.group_ids:
            return 'manager'
        if driver in self.group_ids:
            return 'driver'
        if self.share:
            return 'customer'
        return False

    def _compute_fleetops_role(self):
        for u in self:
            u.fleetops_role = u._get_fleetops_role()

    def _search_fleetops_role(self, operator, value):
        if operator not in ('=', '!='):
            raise UserError("Only 'is' / 'is not' filters are supported on Fleet Ops Role.")
        users = self.sudo().with_context(active_test=False).search([])
        ids = [u.id for u in users if u._get_fleetops_role() == value]
        if operator == '!=':
            return [('id', 'not in', ids)]
        return [('id', 'in', ids)]

    def _inverse_fleetops_role(self):
        if not self.env.user.has_group('fleetops.group_fleetops_owner'):
            raise AccessError("Only a Company Owner can change Fleet Ops roles.")
        driver = self.env.ref('fleetops.group_fleetops_driver')
        manager = self.env.ref('fleetops.group_fleetops_manager')
        owner = self.env.ref('fleetops.group_fleetops_owner')
        for u in self:
            role = u.fleetops_role
            if u.share:
                if role == 'customer':
                    continue
                raise UserError("Customers can't be given a staff role. Staff accounts are created with Invite Member.")
            if role == 'customer':
                raise UserError("Customer is not a staff role. Pick Driver, Fleet Manager or Company Owner.")
            u.sudo().write({'group_ids': [(3, driver.id), (3, manager.id), (3, owner.id)]})
            if role == 'driver':
                u.sudo().write({'group_ids': [(4, driver.id)]})
            elif role == 'manager':
                u.sudo().write({'group_ids': [(4, manager.id)]})
            elif role == 'owner':
                u.sudo().write({'group_ids': [(4, owner.id)]})
