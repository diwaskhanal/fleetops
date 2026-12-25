from odoo import http
from odoo.http import request

from .common import EMAIL, allow_attempt, too_many_attempts


class FleetopsSite(http.Controller):
    """The public pages about the service."""

    def _plans(self):
        return request.env['fleetops.plan'].sudo().search([('public', '=', True)])

    @http.route('/home', type='http', auth='public', website=True, methods=['GET'], sitemap=False)
    def home(self, **kw):
        return request.render('fleetops.site_home', {'plans': self._plans()})

    @http.route('/services', type='http', auth='public', website=True, methods=['GET'])
    def services(self, **kw):
        return request.render('fleetops.site_services', {})

    @http.route('/about', type='http', auth='public', website=True, methods=['GET'])
    def about(self, **kw):
        return request.render('fleetops.site_about', {'platform': request.env.ref('base.main_company').sudo()})

    @http.route('/contactus', type='http', auth='public', website=True, methods=['GET', 'POST'], csrf=True)
    def contact(self, **post):
        Message = request.env['fleetops.message'].sudo()
        topics = Message._fields['topic'].selection
        user = request.env.user
        values = {'topic': post.get('topic') or ''}
        if not user._is_public():
            values.update(name=user.name, email=user.email or '')
        error = None
        if request.httprequest.method == 'POST':
            if not allow_attempt('contact', 5, 60):
                return too_many_attempts()
            limits = {'name': 120, 'email': 200, 'company_name': 120, 'topic': 20, 'body': 4000}
            values = {k: (post.get(k) or '').strip()[:size] for k, size in limits.items()}
            if values['topic'] not in dict(topics):
                values['topic'] = 'other'
            if not (values['name'] and values['email'] and values['body']):
                error = 'Please fill in your name, email and message.'
            elif not EMAIL.match(values['email']):
                error = 'Please check the email address.'
            else:
                if not post.get('website'):   # people do not see this field, only programs fill it in
                    Message.create(values)
                return request.redirect('/contactus/sent')
        return request.render('fleetops.site_contact', {
            'platform': request.env.ref('base.main_company').sudo(), 'topics': topics, 'values': values, 'error': error})

    @http.route('/contactus/sent', type='http', auth='public', website=True, methods=['GET'], sitemap=False)
    def contact_sent(self, **kw):
        return request.render('fleetops.site_contact_sent', {})
