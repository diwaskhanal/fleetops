from odoo.http import request

from odoo.addons.website.controllers.main import Website

from .admin_engine import has_role


class FleetopsLogin(Website):
    """After signing in, everyone starts on the page they need."""

    def _login_redirect(self, uid, redirect=None):
        if not redirect:
            user = request.env['res.users'].sudo().browse(uid)
            if user.has_group('fleetops.group_fleetops_driver_only'):
                redirect = '/fleet/driver'
            elif has_role(user, 'manager') or has_role(user, 'marketing') or has_role(user, 'custom'):
                redirect = '/fleet/admin'
            elif has_role(user, 'platform'):
                redirect = '/fleet/platform'
            elif user.share and request.env['fleetops.customer'].sudo().search_count([('user_id', '=', uid)], limit=1):
                redirect = '/fleet/my'
        return super()._login_redirect(uid, redirect=redirect)
