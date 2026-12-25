from odoo import fields, http
from odoo.http import request

from .common import account_error, allow_attempt, too_many_attempts


class FleetopsCustomerSignup(http.Controller):

    def _get_valid_invite(self, token):
        invite = request.env['fleetops.customer.invite'].sudo().search(
            [('token', '=', token), ('state', '=', 'pending')], limit=1)
        if not invite:
            return False
        if invite.expires_at and invite.expires_at < fields.Datetime.now():
            return False
        return invite

    @http.route('/fleet/customer/join/<string:token>', type='http', auth='public', website=True, methods=['GET'])
    def customer_join_form(self, token, **kw):
        invite = self._get_valid_invite(token)
        if not invite:
            return request.render('fleetops.customer_invite_invalid_template')
        return request.render('fleetops.customer_signup_template', {
            'invite': invite,
            'company': invite.company_id,
            'error': None,
            'values': {'name': invite.name or '', 'email': invite.email or '', 'phone': ''},
        })

    @http.route('/fleet/customer/join/<string:token>/submit', type='http', auth='public', website=True, methods=['POST'], csrf=True)
    def customer_join_submit(self, token, **post):
        if not allow_attempt('join', 30, 60):
            return too_many_attempts()
        invite = self._get_valid_invite(token)
        if not invite:
            return request.render('fleetops.customer_invite_invalid_template')

        company = invite.company_id
        name = (post.get('name') or invite.name or '').strip()[:120]
        email = (invite.email or post.get('email') or '').strip().lower()
        phone = (post.get('phone') or '').strip()[:40]
        password = post.get('password') or ''
        error = account_error(name, email, password, post.get('password_confirm'), post.get('terms'))
        if error:
            return request.render('fleetops.customer_signup_template', {
                'invite': invite, 'company': company, 'error': error, 'values': {'name': name, 'email': email, 'phone': phone}})

        Users = request.env['res.users'].sudo()
        Customer = request.env['fleetops.customer'].sudo()
        # Only take over an existing customer card when the company itself sent the invitation
        # to that address. With an open link anybody could type somebody else's email.
        customer = Customer.search([('email', '=ilike', email), ('company_id', '=', company.id),
                                    ('user_id', '=', False)], limit=1) if invite.email else Customer
        if not customer:
            customer = Customer.create({
                'name': name,
                'email': email,
                'phone': phone,
                'company_id': company.id,
            })

        portal_group = request.env.ref('base.group_portal')
        user = Users.with_context(no_reset_password=True).create({
            'name': name,
            'login': email,
            'email': email,
            'password': password,
            'company_id': company.id,
            'company_ids': [(6, 0, [company.id])],
            'fleetops_terms_accepted_at': fields.Datetime.now(),
            'group_ids': [(6, 0, [portal_group.id])],
        })
        customer.write({'user_id': user.id})
        invite.write({'state': 'used', 'customer_id': customer.id})
        return request.redirect('/web/login?redirect=/fleet/my')
