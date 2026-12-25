from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

ROLE_GROUPS = {
    'driver': 'fleetops.group_fleetops_driver',
    'manager': 'fleetops.group_fleetops_manager',
    'owner': 'fleetops.group_fleetops_owner',
}
# What a company owner may change on a team member. Everything else (password,
# groups, companies, email) belongs to the person or to the system administrator.
OWNER_WRITEABLE = {'active', 'fleetops_role'}


class ResUsers(models.Model):
    _inherit = 'res.users'

    fleetops_role = fields.Selection([
        ('driver', 'Driver'),
        ('manager', 'Fleet Manager'),
        ('owner', 'Company Owner'),
        ('customer', 'Customer'),
    ], string='Fleet Ops Role', compute='_compute_fleetops_role',
        inverse='_inverse_fleetops_role', search='_search_fleetops_role', store=False)
    fleetops_terms_accepted_at = fields.Datetime(string='Accepted terms and privacy notice', readonly=True, copy=False)

    def _get_fleetops_role(self):
        self.ensure_one()
        groups = self.sudo().group_ids
        for role in ('owner', 'manager', 'driver'):
            if self.env.ref(ROLE_GROUPS[role]) in groups:
                return role
        return 'customer' if self.share else False

    def _compute_fleetops_role(self):
        for u in self:
            u.fleetops_role = u._get_fleetops_role()

    def _search_fleetops_role(self, operator, value):
        if operator not in ('=', '!=', 'in', 'not in'):
            raise UserError("Only 'is' / 'is not' filters are supported on Fleet Ops Role.")
        wanted = set(value) if operator in ('in', 'not in') else {value}
        users = self.sudo().with_context(active_test=False).search([])
        ids = [u.id for u in users if u._get_fleetops_role() in wanted]
        return [('id', 'in' if operator in ('=', 'in') else 'not in', ids)]

    def _inverse_fleetops_role(self):
        if not self.env.su and not self.env.user.has_group('fleetops.group_fleetops_owner'):
            raise AccessError("Only a Company Owner can change Fleet Ops roles.")
        groups = {role: self.env.ref(xmlid) for role, xmlid in ROLE_GROUPS.items()}
        for u in self:
            role = u.fleetops_role
            if u.share:
                if role == 'customer':
                    continue
                raise UserError("Customers can't be given a staff role. Staff accounts are created with Invite Member.")
            if role == 'customer':
                raise UserError("Customer is not a staff role. Pick Driver, Fleet Manager or Company Owner.")
            commands = [(3, g.id) for g in groups.values()]
            if role:
                commands.append((4, groups[role].id))
            u.sudo().write({'group_ids': commands})

    # ---------------- who may change whom ----------------
    def _fleetops_check_user_write(self, vals):
        me = self.env.user
        if self.env.su or me.has_group('base.group_erp_manager'):
            return
        if self == me and set(vals) <= set(self.SELF_WRITEABLE_FIELDS):
            return
        if set(vals) - OWNER_WRITEABLE:
            raise AccessError("You can only change a team member's role, or switch their account on or off.")
        if any(u.has_group('base.group_erp_manager') for u in self.sudo()):
            raise AccessError("The system administrator's account cannot be changed here.")

    def _fleetops_companies_with_owner(self, companies):
        owner_group = self.env.ref('fleetops.group_fleetops_owner')
        users = self.env['res.users'].sudo().search([
            ('company_id', 'in', companies.ids), ('group_ids', 'in', owner_group.id), ('active', '=', True)])
        return users.company_id

    def write(self, vals):
        self._fleetops_check_user_write(vals)
        guard = bool({'active', 'fleetops_role', 'group_ids'} & set(vals)) and not self.env.su
        before = self._fleetops_companies_with_owner(self.sudo().company_id) if guard else None
        res = super().write(vals)
        if guard and before - self._fleetops_companies_with_owner(before):
            raise UserError("A company needs at least one active owner. Make someone else an owner first.")
        return res

    @api.model_create_multi
    def create(self, vals_list):
        users = super().create(vals_list)
        users._fleetops_keep_contact_private()
        return users

    def _fleetops_keep_contact_private(self):
        """Tie the contact card of a user to their company, so that other companies on
        the same system cannot look up their name, email or phone number."""
        for user in self.sudo():
            partner = user.partner_id
            if (user._is_public() or user.has_group('base.group_erp_manager') or len(user.company_ids) != 1
                    or partner.company_id or len(partner.with_context(active_test=False).user_ids) > 1):
                continue
            partner.company_id = user.company_id
