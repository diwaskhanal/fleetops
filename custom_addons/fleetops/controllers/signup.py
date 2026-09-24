from odoo import http
from odoo.http import request


class FleetopsSignup(http.Controller):

    @http.route('/fleet/signup', type='http', auth='public', website=True, methods=['GET'])
    def signup_form(self, **kw):
        return request.render('fleetops.signup_template', {'error': kw.get('error')})

    @http.route('/fleet/signup/submit', type='http', auth='public', website=True, methods=['POST'], csrf=True)
    def signup_submit(self, **post):
        name = post.get('company_name')
        owner_name = post.get('owner_name')
        email = post.get('email')
        password = post.get('password')

        if not all([name, owner_name, email, password]):
            return request.redirect('/fleet/signup?error=missing')

        if request.env['res.users'].sudo().search([('login', '=', email)], limit=1):
            return request.redirect('/fleet/signup?error=exists')

        company = request.env['res.company'].sudo().create({'name': name})
        group_owner = request.env.ref('fleetops.group_fleetops_owner')
        dashboard_action = request.env.ref('fleetops.action_fleetops_shipment')
        request.env['res.users'].sudo().with_context(no_reset_password=True).create({
            'name': owner_name,
            'login': email,
            'email': email,
            'password': password,
            'company_id': company.id,
            'company_ids': [(6, 0, [company.id])],
            'group_ids': [(4, group_owner.id)],
            'action_id': dashboard_action.id,
        })
        return request.redirect('/web/login')
