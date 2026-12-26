import re

from odoo.http import request

MIN_PASSWORD = 8
EMAIL = re.compile(r'^[^@\s]+@[^@\s]+\.[^@\s]+$')


def allow_attempt(purpose, limit, minutes):
    """Slow down people (or programs) who try the same public form over and over."""
    return request.env['fleetops.rate.limit'].sudo()._allow(purpose, request.httprequest.remote_addr or '', limit, minutes)


def too_many_attempts():
    response = request.render('fleetops.too_many_attempts')
    response.status_code = 429
    return response


def account_error(name, email, password, confirm, accepted):
    """The same checks for every sign-up form. Returns an error code, or False."""
    if not name or not email or not password:
        return 'missing'
    if not EMAIL.match(email):
        return 'email'
    if len(password) < MIN_PASSWORD:
        return 'short'
    if password != confirm:
        return 'mismatch'
    if not accepted:
        return 'terms'
    if request.env['res.users'].sudo().with_context(active_test=False).search_count([('login', '=ilike', email.replace('_', r'\_').replace('%', r'\%'))]):
        return 'exists'
    return False


def finish_signup(user, start):
    """Last step of every sign-up form: straight to the login page, or first to the mailbox."""
    if user._fleetops_start_confirmation():
        request.session['fleet_confirm_email'] = user.login
        return request.redirect('/fleet/confirm')
    return request.redirect('/web/login' + ('?redirect=' + start if start else ''))
