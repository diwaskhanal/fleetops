import json

from odoo import fields, http
from odoo.http import request

from .common import allow_attempt


class FleetopsAccount(http.Controller):
    """The customer's own data: see it, correct it, take it along, ask to have it erased."""

    def _customer(self):
        return request.env['fleetops.customer'].sudo().search([('user_id', '=', request.env.user.id)], limit=1)

    @http.route('/fleet/privacy', type='http', auth='public', website=True, methods=['GET'])
    def privacy(self, **kw):
        return request.render('fleetops.privacy_page', self._legal_values())

    @http.route('/fleet/terms', type='http', auth='public', website=True, methods=['GET'])
    def terms(self, **kw):
        return request.render('fleetops.terms_page', self._legal_values())

    def _legal_values(self):
        company = request.env.ref('base.main_company').sudo()
        user = request.env.user
        fleet = user.sudo().company_id if not user._is_public() else request.env['res.company']
        days = request.env['fleetops.proof.config']._for_company(fleet).route_history_days if fleet else 30
        return {'platform': company, 'fleet': fleet if fleet != company else False, 'history_days': days}

    @http.route('/fleet/my/account', type='http', auth='user', website=True, methods=['GET', 'POST'], csrf=True, sitemap=False)
    def account(self, **post):
        customer = self._customer()
        if not customer:
            return request.not_found()
        error = saved = False
        if request.httprequest.method == 'POST':
            name = (post.get('name') or '').strip()[:120]
            if not name:
                error = 'Please fill in your name.'
            else:
                customer.write({'name': name, 'phone': (post.get('phone') or '').strip()[:40],
                                'address': (post.get('address') or '').strip()[:200]})
                saved = True
        places = request.env['fleetops.location'].sudo().search([('customer_id', '=', customer.id)])
        return request.render('fleetops.portal_account', {
            'customer': customer, 'error': error, 'saved': saved, 'places': places, 'asked': post.get('asked')})

    @http.route('/fleet/my/account/data', type='http', auth='user', website=True, methods=['GET'], sitemap=False)
    def download(self, **kw):
        customer = self._customer()
        if not customer:
            return request.not_found()
        return request.make_response(json.dumps(customer._personal_data(), indent=2, ensure_ascii=False), headers=[
            ('Content-Type', 'application/json; charset=utf-8'), ('Cache-Control', 'no-store'),
            ('Content-Disposition', 'attachment; filename="my-data.json"')])

    @http.route('/fleet/my/account/erase', type='http', auth='user', website=True, methods=['POST'], csrf=True)
    def ask_erase(self, **post):
        customer = self._customer()
        if not customer:
            return request.not_found()
        if allow_attempt('erase', 3, 1440):
            customer.message_post(body='%s asked to have their personal data erased.' % customer.name)
            group = request.env.ref('fleetops.group_fleetops_owner')
            for owner in customer.company_id._fleet_managers().filtered(lambda u: group in u.all_group_ids):
                customer.activity_schedule('mail.mail_activity_data_todo', date_deadline=fields.Date.add(fields.Date.today(), days=14),
                                           summary='Erase personal data', user_id=owner.id,
                                           note='The customer asked for this on their account page. Open the customer and choose "Erase personal data".')
        return request.redirect('/fleet/my/account?asked=1')

    @http.route('/fleet/my/places/<int:place_id>/remove', type='http', auth='user', website=True, methods=['POST'], csrf=True)
    def remove_place(self, place_id, **post):
        customer = self._customer()
        place = request.env['fleetops.location'].sudo().browse(place_id).exists()
        if not customer or not place or place.customer_id != customer:
            return request.not_found()
        place.active = False
        return request.redirect('/fleet/my/account')
