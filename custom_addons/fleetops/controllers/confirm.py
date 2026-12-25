from odoo import http
from odoo.http import request

from .common import allow_attempt, too_many_attempts


class FleetopsConfirmEmail(http.Controller):
    """A new account works once the person has opened the link in our email."""

    def _page(self, step, **values):
        return request.render('fleetops.confirm_page', dict({'step': step, 'email': '', 'token': ''}, **values))

    @http.route('/fleet/confirm', type='http', auth='public', website=True, methods=['GET'], sitemap=False)
    def waiting(self, **kw):
        email = request.session.get('fleet_confirm_email') or ''
        return self._page('sent' if email else 'ask', email=email)

    @http.route('/fleet/confirm/again', type='http', auth='public', website=True, methods=['POST'], csrf=True)
    def again(self, email='', **post):
        email = email.strip().lower()[:200]
        if not allow_attempt('confirm_mail', 10, 60):
            return too_many_attempts()
        if request.env['fleetops.rate.limit'].sudo()._allow('confirm_mail_to', email, 4, 60):
            request.env['res.users'].sudo().search([('login', '=', email)])._fleetops_send_confirmation()
        # Always the same answer, so nobody can find out who has an account.
        return self._page('again', email=email)

    # Mail programs open links by themselves to check them. So the link shows a button, and only the button confirms.
    @http.route('/fleet/confirm/<string:token>', type='http', auth='public', website=True, methods=['GET', 'POST'], csrf=True, sitemap=False)
    def confirm(self, token, **kw):
        user = request.env['res.users']._fleetops_user_from_link(token)
        if not user:
            return self._page('invalid')
        if request.httprequest.method == 'POST' or not user.fleetops_email_pending:
            user._fleetops_set_confirmed()
            request.session.pop('fleet_confirm_email', None)
            return self._page('done')
        return self._page('button', email=user.login, token=token)
