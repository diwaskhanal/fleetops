from odoo import fields, http
from odoo.http import request

from .common import account_error, allow_attempt, finish_signup, too_many_attempts

ROLE_GROUPS = {
    'driver': 'fleetops.group_fleetops_driver',
    'marketing': 'fleetops.group_fleetops_marketing',
    'manager': 'fleetops.group_fleetops_manager',
    'owner': 'fleetops.group_fleetops_owner',
}


class FleetopsTeamSignup(http.Controller):

    def _get_valid_invite(self, token):
        invite = request.env['fleetops.team.invitation'].sudo().search(
            [('token', '=', token), ('state', '=', 'pending')], limit=1)
        if not invite:
            return False
        if invite.expires_at and invite.expires_at < fields.Datetime.now():
            return False
        return invite

    @http.route('/fleet/team/join/<string:token>', type='http', auth='public', website=True, methods=['GET'])
    def team_join_form(self, token, **kw):
        invite = self._get_valid_invite(token)
        if not invite:
            return request.render('fleetops.team_invite_invalid_template')
        return request.render('fleetops.team_signup_template', {
            'invite': invite,
            'company': invite.company_id,
            'role_label': dict(invite._fields['fleetops_role']._description_selection(invite.env)).get(invite.fleetops_role, ''),
            'error': kw.get('error'),
        })

    @http.route('/fleet/team/join/<string:token>/submit', type='http', auth='public', website=True,
                methods=['POST'], csrf=True)
    def team_join_submit(self, token, **post):
        if not allow_attempt('join', 30, 60):
            return too_many_attempts()
        invite = self._get_valid_invite(token)
        if not invite:
            return request.render('fleetops.team_invite_invalid_template')
        back = '/fleet/team/join/%s?error=' % token
        name = (post.get('name') or invite.name or '').strip()
        email = (invite.email or '').strip().lower()
        password = post.get('password') or ''
        error = account_error(name, email, password, post.get('password_confirm'), post.get('terms'))
        if error:
            return request.redirect(back + error)
        Users = request.env['res.users'].sudo()

        company = invite.company_id
        own = Users._fleetops_role_from(invite.fleetops_role)
        if invite.fleetops_role not in ROLE_GROUPS and own.company_id != company:
            return request.render('fleetops.team_invite_invalid_template')
        role_group = request.env.ref(ROLE_GROUPS.get(invite.fleetops_role) or 'fleetops.group_fleetops_custom')
        internal_group = request.env.ref('base.group_user')
        user = Users.with_context(no_reset_password=True).create({
            'name': name,
            'login': email,
            'email': email,
            'password': password,
            'company_id': company.id,
            'company_ids': [(6, 0, [company.id])],
            'fleetops_terms_accepted_at': fields.Datetime.now(),
            'group_ids': [(4, internal_group.id), (4, role_group.id)],
        })
        if own:
            user._fleetops_take_role(own)
        redirect_to = '/fleet/admin'
        if invite.fleetops_role == 'driver':
            Driver = request.env['fleetops.driver'].sudo()
            existing = Driver.search([('email', '=', email), ('company_id', '=', company.id),
                                      ('user_id', '=', False)], limit=1)
            if existing:
                existing.write({'user_id': user.id})
            else:
                Driver.create({'name': name, 'license_number': 'TO BE ADDED', 'email': email,
                               'user_id': user.id, 'company_id': company.id})
            redirect_to = '/fleet/driver'
        invite.write({'state': 'used', 'user_id': user.id})
        return finish_signup(user, redirect_to)
