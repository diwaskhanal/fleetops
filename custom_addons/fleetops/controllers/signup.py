from odoo import fields, http
from odoo.http import request

from .common import account_error, allow_attempt, too_many_attempts


class FleetopsSignup(http.Controller):

    def _open(self):
        return request.env['ir.config_parameter'].sudo().get_param('fleetops.company_signup', 'on') != 'off'

    def _plans(self):
        return request.env['fleetops.plan'].sudo().search([('public', '=', True)])

    @http.route('/fleet/pricing', type='http', auth='public', website=True, methods=['GET'])
    def pricing(self, **kw):
        if not self._open():
            return request.not_found()
        return request.render('fleetops.pricing_page', {'plans': self._plans()})

    @http.route('/fleet/signup', type='http', auth='public', website=True, methods=['GET'])
    def signup_form(self, **kw):
        return self._form(kw)

    def _form(self, values, error=None):
        if not self._open():
            return request.not_found()
        plans = self._plans()
        try:
            chosen = plans.filtered(lambda p: p.id == int(values.get('plan') or 0)) or plans.filtered('highlight') or plans
        except ValueError:
            chosen = plans
        return request.render('fleetops.signup_template', {
            'error': error, 'plans': plans, 'chosen': chosen[:1],
            'values': {k: values.get(k) or '' for k in ('company_name', 'owner_name', 'email')}})

    @http.route('/fleet/signup/submit', type='http', auth='public', website=True, methods=['POST'], csrf=True)
    def signup_submit(self, **post):
        if not self._open():
            return request.not_found()
        if not allow_attempt('company_signup', 10, 60):
            return too_many_attempts()
        company_name = (post.get('company_name') or '').strip()[:120]
        owner_name = (post.get('owner_name') or '').strip()[:120]
        email = (post.get('email') or '').strip().lower()
        password = post.get('password') or ''
        error = account_error(company_name and owner_name, email, password, post.get('password_confirm'), post.get('terms'))
        if not error and request.env['res.company'].sudo().search_count([('name', '=', company_name)]):
            error = 'company'
        if error:
            return self._form(post, error)
        plans = self._plans()
        chosen = plans.filtered(lambda p: str(p.id) == post.get('plan')) or plans[:1]

        company = request.env['res.company'].sudo().create({'name': company_name, 'email': email})
        request.env['res.users'].sudo().with_context(no_reset_password=True).create({
            'name': owner_name, 'login': email, 'email': email, 'password': password,
            'company_id': company.id, 'company_ids': [(6, 0, [company.id])],
            'group_ids': [(6, 0, [request.env.ref('base.group_user').id, request.env.ref('fleetops.group_fleetops_owner').id])],
            'action_id': request.env.ref('fleetops.action_fleetops_kpi_dashboard').id,
            'fleetops_terms_accepted_at': fields.Datetime.now(),
        })
        request.env['fleetops.proof.config']._for_company(company)
        if chosen:
            request.env['fleetops.subscription']._start_trial(company, chosen)
        return request.redirect('/web/login')
