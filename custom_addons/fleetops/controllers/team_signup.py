from odoo import fields, http
from odoo.http import request

ROLE_GROUPS = {
    'driver': 'fleetops.group_fleetops_driver',
    'manager': 'fleetops.group_fleetops_manager',
    'owner': 'fleetops.group_fleetops_owner',
}
ROLE_LABELS = {'driver': 'Driver', 'manager': 'Fleet Manager', 'owner': 'Company Owner'}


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
            'role_label': ROLE_LABELS.get(invite.fleetops_role, ''),
            'error': kw.get('error'),
        })

    @http.route('/fleet/team/join/<string:token>/submit', type='http', auth='public', website=True,
                methods=['POST'], csrf=True)
    def team_join_submit(self, token, **post):
        invite = self._get_valid_invite(token)
        if not invite:
            return request.render('fleetops.team_invite_invalid_template')
        back = '/fleet/team/join/%s?error=' % token
        name = (post.get('name') or invite.name or '').strip()
        email = (invite.email or '').strip()
        password = post.get('password') or ''
        if not name or not email or not password:
            return request.redirect(back + 'missing')
        if len(password) < 8:
            return request.redirect(back + 'short')
        if password != post.get('password_confirm'):
            return request.redirect(back + 'mismatch')
        Users = request.env['res.users'].sudo()
        if Users.with_context(active_test=False).search([('login', '=', email)], limit=1):
            return request.redirect(back + 'exists')

        company = invite.company_id
        role_group = request.env.ref(ROLE_GROUPS[invite.fleetops_role])
        internal_group = request.env.ref('base.group_user')
        home_action = request.env.ref('fleetops.action_fleetops_shipment')
        user = Users.with_context(no_reset_password=True).create({
            'name': name,
            'login': email,
            'email': email,
            'password': password,
            'company_id': company.id,
            'company_ids': [(6, 0, [company.id])],
            'group_ids': [(4, internal_group.id), (4, role_group.id)],
            'action_id': home_action.id,
        })
        redirect_to = '/odoo'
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
            user.write({'action_id': request.env.ref('fleetops.action_fleetops_driver_app').id})
        invite.write({'state': 'used', 'user_id': user.id})
        return request.redirect('/web/login?redirect=' + redirect_to)
