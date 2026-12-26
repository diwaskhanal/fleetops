from markupsafe import Markup

from odoo import api, fields, models
from odoo.exceptions import AccessDenied, AccessError, UserError
from odoo.tools import config
from odoo.tools.misc import hash_sign, verify_hash_signed

CONFIRM_SCOPE = 'fleetops-confirm-email'
CONFIRM_HOURS = 48

ROLE_GROUPS = {
    'driver': 'fleetops.group_fleetops_driver',
    'marketing': 'fleetops.group_fleetops_marketing',
    'manager': 'fleetops.group_fleetops_manager',
    'owner': 'fleetops.group_fleetops_owner',
}
# What a company owner may change on a team member. Everything else (password,
# groups, companies, email) belongs to the person or to the system administrator.
OWNER_WRITEABLE = {'active', 'fleetops_role'}


class ResUsers(models.Model):
    _inherit = 'res.users'

    fleetops_role = fields.Selection(lambda self: self._fleetops_role_choices() + [('customer', 'Customer')], string='Fleet Ops Role', compute='_compute_fleetops_role',
        inverse='_inverse_fleetops_role', search='_search_fleetops_role', store=False)
    fleetops_terms_accepted_at = fields.Datetime(string='Accepted terms and privacy notice', readonly=True, copy=False)

    fleetops_email_pending = fields.Boolean(string='Email not confirmed yet', readonly=True, copy=False,
                                            groups='base.group_erp_manager')

    # ---------------- confirming an email address ----------------
    @api.model
    def _fleetops_confirm_needed(self):
        """Only when this installation can send email: otherwise nobody could ever get in."""
        return self.env['ir.config_parameter'].sudo().get_param('fleetops.confirm_email', 'on') != 'off' and self._fleetops_can_mail()

    @api.model
    def _fleetops_can_mail(self):
        return bool(self.env['ir.mail_server'].sudo().search_count([], limit=1)
                    or config.get('smtp_server') not in (False, None, '', 'localhost'))

    def _fleetops_start_confirmation(self):
        """Called for a new account. True when the person has to open the link in the email first."""
        self.ensure_one()
        if not self._fleetops_confirm_needed():
            return False
        self.sudo().fleetops_email_pending = True
        self._fleetops_send_confirmation()
        return True

    def _fleetops_confirm_link(self):
        self.ensure_one()
        env = self.sudo().env
        base = env['ir.config_parameter'].get_param('web.base.url', '')
        # The address is part of the signature: a link for an old address stops working.
        return '%s/fleet/confirm/%s' % (base, hash_sign(env, CONFIRM_SCOPE, [self.id, self.login], expiration_hours=CONFIRM_HOURS))

    def _fleetops_send_confirmation(self):
        for user in self.sudo().filtered('fleetops_email_pending'):
            body = Markup(
                '<p>Hello %s,</p><p>Please confirm that this is your email address. The link works for %s hours.</p>'
                '<p><a href="%s">Confirm my email</a></p>'
                '<p>Did you not sign up? Then you can ignore this email, and nothing happens.</p>'
            ) % (user.name, CONFIRM_HOURS, user._fleetops_confirm_link())
            self.env['mail.mail'].sudo().create({
                'subject': 'Please confirm your email address', 'body_html': body, 'email_to': user.login, 'auto_delete': True,
            }).send(raise_exception=False)

    @api.model
    def _fleetops_user_from_link(self, token):
        try:
            data = verify_hash_signed(self.sudo().env, CONFIRM_SCOPE, token)
        except Exception:
            data = None
        user = self.sudo().browse(data[0]).exists() if data else self.browse()
        return user if user and user.login == data[1] else self.browse()

    def _fleetops_set_confirmed(self):
        self.sudo().filtered('fleetops_email_pending').write({'fleetops_email_pending': False})

    def _check_credentials(self, credential, env):
        res = super()._check_credentials(credential, env)
        # Asked after the password, so that a stranger cannot find out which addresses are waiting.
        if self.sudo().fleetops_email_pending:
            raise AccessDenied("Please confirm your email address first. We sent you a link.")
        return res

    def signup(self, values, token=None):
        res = super().signup(values, token=token)
        if token:   # a new password was set with a link from the mailbox: that proves the address too
            self.sudo().search([('login', '=', res[0])])._fleetops_set_confirmed()
        return res

    def _get_fleetops_role(self):
        self.ensure_one()
        groups = self.sudo().group_ids
        for role in ('owner', 'manager', 'marketing', 'driver'):
            if self.env.ref(ROLE_GROUPS[role]) in groups:
                return role
        own = self.sudo().fleetops_role_id
        if own:
            return 'role_%d' % own.id
        return 'customer' if self.share else False

    def _compute_fleetops_role(self):
        known = dict(self._fields['fleetops_role']._description_selection(self.env))
        for u in self:
            role = u._get_fleetops_role()
            u.fleetops_role = role if role in known else False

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
                raise UserError("Customer is not a staff role. Pick another one.")
            own = self._fleetops_role_from(role)
            if role and role not in groups and (not own or own.company_id != u.company_id):
                raise UserError("This role does not exist in your company.")
            commands = [(3, g.id) for g in groups.values()]
            if role in groups:
                commands.append((4, groups[role].id))
            u.sudo().write({'group_ids': commands})
            u._fleetops_take_role(own)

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
