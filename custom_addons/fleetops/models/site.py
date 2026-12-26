import base64
import json
from datetime import timedelta

from odoo import api, fields, models
from odoo.http import request
from odoo.tools import file_open


class FleetopsMessage(models.Model):
    """A message from the contact page. Only the platform team can read it."""
    _name = 'fleetops.message'
    _description = 'Contact Message'
    _order = 'id desc'

    name = fields.Char(required=True)
    email = fields.Char(required=True)
    company_name = fields.Char(string='Company')
    topic = fields.Selection([
        ('sales', 'Plans and prices'), ('start', 'Getting started'), ('help', 'Help with my account'),
        ('privacy', 'Privacy and my data'), ('other', 'Something else')], default='other', required=True)
    body = fields.Text(string='Message', required=True)
    state = fields.Selection([('new', 'New'), ('done', 'Answered')], default='new', required=True, index=True)

    @api.autovacuum
    def _gc_old_messages(self):
        """The privacy notice promises this."""
        self.sudo().search([('create_date', '<', fields.Datetime.now() - timedelta(days=365))]).unlink()


class Website(models.Model):
    _inherit = 'website'

    def _fleetops_demo_accounts(self):
        """Made-up accounts for one-click sign-in. Only the database called "demo" ever shows them."""
        if self.env.cr.dbname != 'demo':
            return []
        return json.loads(self.env['ir.config_parameter'].sudo().get_param('fleetops.demo_accounts') or '[]')

    def _fleetops_signup_open(self):
        return self.env['ir.config_parameter'].sudo().get_param('fleetops.company_signup', 'on') != 'off'

    fleetops_header_stays = fields.Boolean(string='The menu stays at the top while people scroll', default=True)

    @api.model
    def _fleetops_setup_site(self):
        """Once: give an untouched Odoo website our name, logo and home page. Whatever somebody changed already stays."""
        param = self.env['ir.config_parameter'].sudo()
        if not param.get_param('fleetops.header_ready'):
            # Odoo's own effect hides the menu first and brings it back later. Ours simply stays, see fleetops_header_stays.
            param.set_param('fleetops.header_ready', '1')
            self._fleetops_switch_off('website.header_visibility_standard')
        if not param.get_param('fleetops.menu_words'):
            # Odoo keeps a copy of the menu for every website. A name the owner chose stays.
            param.set_param('fleetops.menu_words', '1')
            for url, old, new in (('/fleet/my', 'Dashboard', 'My deliveries'), ('/fleet/driver', 'Driver Dashboard', 'My trips'),
                                  ('/fleet/admin', 'Admin', 'Fleet pages'), ('/fleet/platform', 'Platform', 'Platform pages')):
                self.env['website.menu'].sudo().search([('url', '=', url), ('name', '=', old)]).write({'name': new})
        if not param.get_param('fleetops.rupee_first'):
            # In Nepal people write Rs 500, but Odoo starts with 500 Rs. Once, so that a later choice of the owner stays.
            param.set_param('fleetops.rupee_first', '1')
            self.env.ref('base.NPR').sudo().position = 'before'
        if param.get_param('fleetops.site_ready'):
            return
        param.set_param('fleetops.site_ready', '1')
        with file_open('fleetops/static/src/img/logo.svg', 'rb') as f:
            logo = base64.b64encode(f.read())
        with file_open('fleetops/static/src/img/icon.svg', 'rb') as f:
            icon = base64.b64encode(f.read())
        for site in self.sudo().search([]):
            values = {}
            if site.name == 'My Website':
                values['name'] = 'Fleet Ops'
            if not site.logo or site.logo == self._default_logo():
                values['logo'] = logo
            if not site.favicon or site.favicon == self._default_favicon():
                values['favicon'] = icon
            home = self.env['website.page'].sudo().search([('url', '=', '/'), ('website_id', 'in', (site.id, False))], order='website_id', limit=1)
            if not site.homepage_url and (not home or '<section' not in (home.view_id.arch_db or '')):
                values['homepage_url'] = '/home'
            site.write(values)
        # Odoo's example phone number and the search box. They can be switched on again in the website editor.
        self._fleetops_switch_off('website.header_text_element', 'website.header_search_box')

    def _fleetops_switch_off(self, *names):
        self.env['ir.ui.view'].sudo().with_context(active_test=False).search([('key', 'in', names)]).write({'active': False})


class ResUsers(models.Model):
    _inherit = 'res.users'

    def _fleetops_account_links(self):
        """The menu of the account area. Everybody sees only what they can open."""
        self.ensure_one()
        role, customer = self._get_fleetops_role(), self.env['fleetops.customer'].sudo().search_count([('user_id', '=', self.id)], limit=1)
        links = [('Overview', '/my', 'fa-home', '', ('/my', '/my/home'))]
        if customer:
            links += [('My deliveries', '/fleet/my', 'fa-truck', 'Follow them, pay and get invoices.', ('/fleet/my',)),
                      ('Book a delivery', '/fleet/my/requests/new', 'fa-plus-circle', 'See the price before you send it.', ())]
        elif role == 'driver':
            links.append(('My trips', '/fleet/driver', 'fa-truck', 'Your next trip and stops.', ()))
        elif role == 'marketing':
            links.append(('Marketing pages', '/fleet/admin', 'fa-users', 'Customers, ratings and results.', ()))
        elif self._fleetops_kind() == 'custom':
            links.append(('Office pages', '/fleet/admin', 'fa-truck', 'Everything your role opens.', ()))
        elif role in ('manager', 'owner'):
            links.append(('Fleet pages', '/fleet/admin', 'fa-truck', 'Shipments, vehicles and people.', ()))
        elif role == 'platform' or self.has_group('fleetops.group_fleetops_platform'):
            links.append(('Platform pages', '/fleet/platform', 'fa-truck', 'Companies, plans and messages.', ()))
        links.append(('My details', '/fleet/my/account' if customer else '/my/account', 'fa-user-o',
                      'Name, phone and address.', ('/fleet/my/account', '/my/account', '/my/addresses', '/my/address')))
        if customer or role == 'owner':
            links.append(('Saved cards', '/my/payment_method', 'fa-credit-card', 'Cards you pay with.', ('/my/payment_method',)))
        links += [('Password and security', '/my/security', 'fa-lock', 'Change your password or sign out everywhere.', ('/my/security', '/my/deactivate_account')),
                  ('Help', '/fleet/help', 'fa-question-circle-o', 'Short answers.', ())]
        return [dict(zip(('label', 'url', 'icon', 'text', 'on'), link)) for link in links]

    def _fleetops_frame(self):
        """The left panel around pages that are not one of the office screens: trips, bookings, account and help."""
        self.ensure_one()
        from ..controllers.admin import FleetopsAdmin   # the controllers are loaded after the models
        from ..controllers.platform import FleetopsPlatform
        here, role = request.httprequest.path.rstrip('/') or '/', self._get_fleetops_role()
        account = [l for l in self._fleetops_account_links() if l['on'] and l['url'] not in ('/my', '/fleet/my', '/fleet/driver')]
        tab = next((l['url'] for l in account if here in l['on']), None)
        if self._fleetops_kind() in ('owner', 'manager', 'marketing', 'custom'):
            frame = FleetopsAdmin()._shell()
        elif self.has_group('fleetops.group_fleetops_platform'):
            frame = FleetopsPlatform()._shell()
        else:
            customer = self.env['fleetops.customer'].sudo().search([('user_id', '=', self.id)], limit=1)

            def link(url, label, icon, active, unread=None):
                return {'url': url, 'label': label, 'icon': icon, 'active': active, 'waiting': False, 'count': unread or 0, 'unread': unread is not None}
            if role == 'driver':
                area, company = '/fleet/driver', self.company_id
                top = [link(area, 'My trips', 'fa-truck', here == area or here.startswith(area + '/trip')),
                       link(area + '/history', 'History', 'fa-history', here == area + '/history'),
                       link(area + '/costs', 'Costs', 'fa-tint', here == area + '/costs')]
            elif customer:
                area, company = '/fleet/my', customer.company_id
                new = here in ('/fleet/my/requests/new', '/fleet/my/requests/quote', '/fleet/my/requests/confirm')
                top = [link(area, 'Overview', 'fa-home', here == area or here.startswith(area + '/shipments')),
                       link(area + '/requests', 'My bookings', 'fa-cube', here.startswith(area + '/requests') and not new),
                       link(area + '/requests/new', 'New booking', 'fa-plus-circle', new)]
            else:
                area, company, top = '/my', self.company_id, []
            if top:
                top.append(link('/fleet/chat', 'Messages', 'fa-comments-o', here.startswith('/fleet/chat'), sum(self.env['fleetops.chat'].sudo()._unread(self).values())))
            frame = {'area': area, 'area_name': company.sudo().name, 'waiting': 0, 'user_role': role, 'beside': [], 'here': here, 'side': [
                top, [link(account[0]['url'], 'Account', 'fa-user-o', bool(tab) or here in ('/my', '/my/home'))],
                [link('/fleet/help', 'Help', 'fa-question-circle-o', here == '/fleet/help')]]}
        if tab:
            frame['title'] = next(l['label'] for l in account if l['url'] == tab)
            frame.update(here=tab, beside=[{'url': l['url'], 'label': l['label'], 'key': '', 'count': 0} for l in account])
        frame.setdefault('title', next((l['label'] for part in frame['side'] for l in part if l['active']), 'Account'))
        return frame
