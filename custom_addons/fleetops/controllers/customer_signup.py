from odoo import fields, http
from odoo.http import request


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
            'error': kw.get('error'),
        })

    @http.route('/fleet/customer/join/<string:token>/submit', type='http', auth='public', website=True, methods=['POST'], csrf=True)
    def customer_join_submit(self, token, **post):
        invite = self._get_valid_invite(token)
        if not invite:
            return request.render('fleetops.customer_invite_invalid_template')

        company = invite.company_id
        name = (post.get('name') or invite.name or '').strip()
        email = (invite.email or post.get('email') or '').strip()
        phone = post.get('phone')
        password = post.get('password')

        if not all([name, email, password]):
            return request.redirect('/fleet/customer/join/%s?error=missing' % token)

        Users = request.env['res.users'].sudo()
        if Users.search([('login', '=', email)], limit=1):
            return request.redirect('/fleet/customer/join/%s?error=exists' % token)

        Customer = request.env['fleetops.customer'].sudo()
        customer = Customer.search([('email', '=', email), ('company_id', '=', company.id)], limit=1)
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
            'group_ids': [(6, 0, [portal_group.id])],
        })
        customer.write({'user_id': user.id})
        invite.write({'state': 'used', 'customer_id': customer.id})
        return request.redirect('/web/login?redirect=/fleet/my/requests')
