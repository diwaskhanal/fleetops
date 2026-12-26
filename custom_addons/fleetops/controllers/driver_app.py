import base64
import logging

from datetime import datetime, timedelta

from odoo import fields, http
from odoo.exceptions import UserError, ValidationError
from odoo.tools import html_escape
from odoo.http import request

from .common import allow_attempt

_logger = logging.getLogger(__name__)
MAX_PHOTO = 8 * 1024 * 1024


class FleetopsDriverApp(http.Controller):

    def _driver(self):
        user = request.env.user
        if user.share or not user.has_group('fleetops.group_fleetops_driver'):
            return None
        driver = request.env['fleetops.driver'].sudo().search([('user_id', '=', user.id)], limit=1)
        return driver or None

    def _trip(self, driver, trip_id):
        trip = request.env['fleetops.shipment'].sudo().browse(trip_id)
        if not trip.exists() or trip.driver_id != driver:
            return None
        return trip

    def _latest_inspection(self, trip):
        return request.env['fleetops.inspection'].sudo().search(
            [('shipment_id', '=', trip.id), ('vehicle_id', '=', trip.vehicle_id.id)], order='id desc', limit=1)

    @http.route('/fleet/driver', type='http', auth='user', website=True)
    def home(self, **kw):
        driver = self._driver()
        if not driver:
            return request.render('fleetops.driver_no_profile')
        env = request.env
        Shipment, Stop = env['fleetops.shipment'].sudo(), env['fleetops.stop'].sudo()
        today = fields.Date.context_today(request.env.user)
        month_start = datetime(today.year, today.month, 1)
        mine = [('driver_id', '=', driver.id)]
        active = Shipment.search(mine + [('status', 'in', ('confirmed', 'in_transit'))], order='scheduled_start asc')
        delivered = Shipment.search(mine + [('status', '=', 'delivered'), ('pod_delivered_at', '>=', month_start)])
        stops_done = Stop.search_count([('shipment_id.driver_id', '=', driver.id), ('state', '=', 'done'),
                                        ('done_at', '>=', month_start)])
        waiting = Stop.search([('shipment_id.driver_id', '=', driver.id), ('state', '=', 'failed_wait')])
        since = fields.Datetime.now() - timedelta(hours=24)
        decided = Stop.search([('shipment_id.driver_id', '=', driver.id), ('decided_at', '>=', since),
                               ('state', '!=', 'failed_wait')])
        blocked = env['fleetops.inspection'].sudo().search(
            [('driver_id', '=', driver.id), ('result', '=', 'blocked'), ('decision', '=', 'pending')])
        vehicles = active.mapped('vehicle_id')
        reminders = env['fleetops.maintenance'].sudo().browse()
        if vehicles:
            reminders = env['fleetops.maintenance'].sudo().search([
                ('vehicle_id', 'in', vehicles.ids), ('status', 'in', ('planned', 'in_progress')),
                ('start_date', '<=', today + timedelta(days=14))], order='start_date asc')
        recent = Shipment.search(mine + [('status', '=', 'delivered')], order='pod_delivered_at desc', limit=5)
        return request.render('fleetops.driver_home', {
            'driver': driver, 'today': today, 'trips': active, 'waiting': waiting, 'decided': decided,
            'blocked': blocked, 'reminders': reminders, 'recent': recent,
            'n_active': len(active), 'n_delivered': len(delivered), 'n_stops': stops_done,
            'km_month': round(sum(delivered.mapped('distance_km')), 1),
            'results': env['fleetops.insight'].sudo()._summary(Shipment.search(mine + [('status', '=', 'delivered'), ('pod_delivered_at', '>=', fields.Datetime.now() - timedelta(days=365))])),
        })

    @http.route('/fleet/driver/trip/<int:trip_id>/map', type='http', auth='user', website=True, methods=['GET'], sitemap=False)
    def trip_map(self, trip_id, **kw):
        driver = self._driver()
        trip = self._trip(driver, trip_id) if driver else None
        if not trip:
            return request.not_found()
        return request.make_json_response(trip._map_data(), headers=[('Cache-Control', 'no-store')])

    @http.route('/fleet/driver/costs', type='http', auth='user', website=True, methods=['GET', 'POST'], csrf=True, sitemap=False)
    def costs(self, **post):
        driver = self._driver()
        if not driver:
            return request.render('fleetops.driver_no_profile')
        env = request.env
        Expense = env['fleetops.expense'].sudo()
        trips = env['fleetops.shipment'].sudo().search(
            [('driver_id', '=', driver.id), ('status', 'in', ('confirmed', 'in_transit', 'delivered'))], order='scheduled_start desc', limit=20)
        vehicles = trips.vehicle_id | driver.vehicle_ids
        currency = env['fleetops.proof.config']._for_company(driver.company_id).currency_id
        errors, values = [], {'trip': post.get('trip') or ''}
        if request.httprequest.method == 'POST':
            values = post
            errors = self._save_cost(driver, trips, vehicles, currency, post)
            if not errors:
                return request.redirect('/fleet/driver/costs?saved=1')
        return request.render('fleetops.driver_costs', {
            'driver': driver, 'trips': trips, 'vehicles': vehicles, 'errors': errors, 'values': values, 'currency': currency,
            'saved': post.get('saved'), 'categories': Expense._fields['category'].selection,
            'costs': Expense.search([('driver_id', '=', driver.id)], limit=20)})

    def _save_cost(self, driver, trips, vehicles, currency, post):
        def number(key):
            try:
                value = float(post.get(key) or 0)
                return value if 0 <= value < 1e9 else -1
            except ValueError:
                return -1
        Expense = request.env['fleetops.expense'].sudo()
        trip = trips.filtered(lambda t: str(t.id) == post.get('trip'))
        vehicle = trip.vehicle_id or vehicles.filtered(lambda v: str(v.id) == post.get('vehicle')) or (vehicles if len(vehicles) == 1 else vehicles[:0])
        amount, litres, odometer = number('amount'), number('litres'), number('odometer')
        errors = []
        if not vehicle:
            errors.append('Choose a trip or a vehicle.')
        if post.get('category') not in dict(Expense._fields['category'].selection):
            errors.append('Choose what the cost was for.')
        if amount <= 0:
            errors.append('Enter the amount.')
        if litres < 0 or odometer < 0:
            errors.append('Please check the numbers.')
        receipt, upload = False, post.get('receipt')
        if upload is not None and getattr(upload, 'filename', ''):
            data = upload.read(MAX_PHOTO + 1)
            if len(data) > MAX_PHOTO:
                errors.append('The photo is too large (8 MB maximum).')
            receipt = base64.b64encode(data)
        if not errors:
            Expense.create({
                'company_id': driver.company_id.id, 'driver_id': driver.id, 'vehicle_id': vehicle.id, 'shipment_id': trip.id,
                'category': post['category'], 'amount': amount, 'currency_id': currency.id, 'litres': litres,
                'odometer_km': odometer, 'note': (post.get('note') or '').strip()[:200], 'receipt': receipt,
                'receipt_filename': 'receipt.jpg' if receipt else False, 'state': 'submitted'})
        return errors

    @http.route('/fleet/driver/history', type='http', auth='user', website=True)
    def history(self, **kw):
        driver = self._driver()
        if not driver:
            return request.render('fleetops.driver_no_profile')
        trips = request.env['fleetops.shipment'].sudo().search(
            [('driver_id', '=', driver.id), ('status', 'in', ('delivered', 'cancelled'))],
            order='write_date desc', limit=50)
        return request.render('fleetops.driver_history', {'driver': driver, 'trips': trips})

    @http.route('/fleet/driver/trip/<int:trip_id>', type='http', auth='user', website=True)
    def trip(self, trip_id, **kw):
        driver = self._driver()
        trip = self._trip(driver, trip_id) if driver else None
        if not trip:
            return request.not_found()
        return self._render_trip(driver, trip, msg=kw.get('msg'))

    def _render_inspect(self, driver, trip, errors=None, values=None):
        Item = request.env['fleetops.checklist.item'].sudo()
        Item._seed_defaults(trip.company_id)
        items = Item.search([('company_id', '=', trip.company_id.id)])
        insp = self._latest_inspection(trip)
        mode = 'checklist'
        if insp and insp.result == 'blocked':
            if insp.decision == 'pending':
                mode = 'waiting'
            elif insp.decision == 'overridden':
                mode = 'odometer'
        return request.render('fleetops.driver_inspect', {
            'driver': driver, 'trip': trip, 'items': items, 'mode': mode, 'inspection': insp,
            'errors': errors or [], 'values': values or {},
        })

    @http.route('/fleet/driver/trip/<int:trip_id>/inspect', type='http', auth='user', website=True)
    def inspect(self, trip_id, **kw):
        driver = self._driver()
        trip = self._trip(driver, trip_id) if driver else None
        if not trip:
            return request.not_found()
        if trip.status != 'confirmed':
            return request.redirect('/fleet/driver/trip/%s' % trip.id)
        return self._render_inspect(driver, trip)

    @http.route('/fleet/driver/trip/<int:trip_id>/start', type='http', auth='user', website=True,
                methods=['POST'], csrf=True)
    def start(self, trip_id, **post):
        driver = self._driver()
        trip = self._trip(driver, trip_id) if driver else None
        if not trip:
            return request.not_found()
        if trip.status != 'confirmed':
            return request.redirect('/fleet/driver/trip/%s' % trip.id)
        vehicle = trip.vehicle_id
        insp = self._latest_inspection(trip)
        if insp and insp.result == 'blocked' and insp.decision == 'pending':
            return request.redirect('/fleet/driver/trip/%s/inspect' % trip.id)
        existing_ok = bool(insp and insp.result == 'blocked' and insp.decision == 'overridden')

        errors = []
        try:
            odometer = float(post.get('odometer') or 0)
        except ValueError:
            odometer = 0.0
        if odometer <= 0:
            errors.append('Enter the current odometer reading.')
        elif odometer < (vehicle.odometer_km or 0.0):
            errors.append('That reading is lower than the last recorded one (%.0f km). Please check it.' % vehicle.odometer_km)

        lines = []
        if not existing_ok:
            items = request.env['fleetops.checklist.item'].sudo().search([('company_id', '=', trip.company_id.id)])
            for item in items:
                state = post.get('item_%d' % item.id)
                note = (post.get('note_%d' % item.id) or '').strip()
                if state not in ('ok', 'problem'):
                    errors.append('Please answer "%s".' % item.name)
                    continue
                photo = False
                if state == 'problem':
                    if not note:
                        errors.append('Please describe the problem with "%s".' % item.name)
                    upload = post.get('photo_%d' % item.id)
                    if upload is not None and getattr(upload, 'filename', ''):
                        data = upload.read()
                        if len(data) > MAX_PHOTO:
                            errors.append('The photo for "%s" is too large (8 MB maximum).' % item.name)
                        else:
                            photo = base64.b64encode(data)
                lines.append((0, 0, {'item_name': item.name, 'critical': item.critical,
                                     'ok': state == 'ok', 'note': note if state == 'problem' else False,
                                     'photo': photo}))
        if errors:
            return self._render_inspect(driver, trip, errors, post)

        if not existing_ok:
            problems = [l[2] for l in lines if not l[2]['ok']]
            critical = any(p['critical'] for p in problems)
            result = 'blocked' if critical else ('issues' if problems else 'ok')
            inspection = request.env['fleetops.inspection'].sudo().create({
                'shipment_id': trip.id, 'vehicle_id': vehicle.id, 'driver_id': driver.id,
                'company_id': trip.company_id.id, 'odometer_km': odometer, 'result': result,
                'decision': 'pending' if critical else False, 'line_ids': lines,
            })
            if result != 'ok':
                inspection._alert_managers(urgent=critical)
            if critical:
                trip.message_post(body='Pre-trip inspection by %s reported a critical problem (%s). '
                                       'The trip is blocked until a manager decides.' % (driver.name, inspection.issue_summary))
                return request.redirect('/fleet/driver/trip/%s?msg=blocked' % trip.id)

        try:
            trip.write({'status': 'in_transit'})
        except (ValidationError, UserError) as exc:
            return self._render_inspect(driver, trip, [str(exc)], post)
        vehicle.sudo().write({'odometer_km': odometer})
        trip.message_post(body='Trip started by %s. Odometer: %.0f km.' % (driver.name, odometer))
        return request.redirect('/fleet/driver/trip/%s?msg=started' % trip.id)


    FAIL_REASONS = [('customer_absent', 'Customer not there'), ('wrong_address', 'Wrong or unclear address'),
                    ('refused', 'Customer refused the cargo'), ('no_access', 'Cannot reach the location'),
                    ('other', 'Other (describe below)')]
    SUGGESTIONS = [('wait', 'Wait here for a while'), ('retry_later', 'Come back to it later in this trip'),
                   ('skip', 'Skip it and continue'), ('return', 'Return the cargo')]
    SKIP_AFTER_MIN = 15

    def _active_stop(self, trip):
        for stop in trip.stop_ids.sorted(lambda s: (s.sequence, s.id)):
            if stop.state in ('pending', 'arrived', 'failed_wait'):
                return stop
        return None

    def _render_trip(self, driver, trip, errors=None, msg=None):
        stops = trip.stop_ids.sorted(lambda s: (s.sequence, s.id))
        current = self._active_stop(trip) if trip.status == 'in_transit' else None
        index = (list(stops.ids).index(current.id) + 1) if current else 0
        wait_left = 0
        if current and current.state == 'failed_wait' and current.fail_at:
            elapsed = (fields.Datetime.now() - current.fail_at).total_seconds() / 60.0
            wait_left = max(0, int(self.SKIP_AFTER_MIN - elapsed + 0.99))
        return request.render('fleetops.driver_trip', {
            'driver': driver, 'trip': trip, 'inspection': self._latest_inspection(trip), 'stops': stops,
            'current': current, 'current_index': index, 'wait_left': wait_left,
            'config': request.env['fleetops.proof.config']._for_company(trip.company_id),
            'crew': request.env['fleetops.loader'].sudo().search([('company_id', '=', trip.company_id.id)]).sorted(
                lambda p: (p.place_id != current.location_id, p.name)) if current and current.kind == 'pickup' else [],
            'fail_reasons': self.FAIL_REASONS, 'suggestions': self.SUGGESTIONS,
            'errors': errors or [], 'msg': msg,
        })

    def _stop_ctx(self, trip_id, stop_id):
        driver = self._driver()
        trip = self._trip(driver, trip_id) if driver else None
        if not trip or trip.status != 'in_transit':
            return driver, None, None
        stop = request.env['fleetops.stop'].sudo().browse(stop_id)
        if not stop.exists() or stop.shipment_id != trip or stop != self._active_stop(trip):
            return driver, trip, None
        return driver, trip, stop

    @http.route('/fleet/driver/trip/<int:trip_id>/stop/<int:stop_id>/arrive', type='http', auth='user',
                website=True, methods=['POST'], csrf=True)
    def stop_arrive(self, trip_id, stop_id, **post):
        driver, trip, stop = self._stop_ctx(trip_id, stop_id)
        if not trip:
            return request.not_found()
        if stop and stop.state == 'pending':
            stop.write({'state': 'arrived', 'arrived_at': fields.Datetime.now()})
            trip.message_post(body='%s arrived at %s.' % (html_escape(driver.name), html_escape(stop.location_id.name)))
        return request.redirect('/fleet/driver/trip/%s' % trip.id)

    @http.route('/fleet/driver/trip/<int:trip_id>/stop/<int:stop_id>/complete', type='http', auth='user',
                website=True, methods=['POST'], csrf=True)
    def stop_complete(self, trip_id, stop_id, **post):
        driver, trip, stop = self._stop_ctx(trip_id, stop_id)
        if not trip:
            return request.not_found()
        if not stop or stop.state != 'arrived':
            return request.redirect('/fleet/driver/trip/%s' % trip.id)
        config = request.env['fleetops.proof.config']._for_company(trip.company_id)
        is_drop = stop.kind == 'dropoff'
        errors = []
        name = (post.get('recipient_name') or '').strip()[:120]
        phone = (post.get('recipient_phone') or '').strip()[:40]
        barcode = (post.get('barcode') or '').strip()[:120]
        note = (post.get('proof_note') or '').strip()[:200]
        if is_drop:
            if config.require_name and not name:
                errors.append('Enter the name of the person who received the cargo.')
            if config.require_phone and not phone:
                errors.append('Enter the recipient phone number.')
            if config.require_barcode and not barcode:
                errors.append('Scan or type the barcode / reference.')
        counted = (post.get('boxes_counted') or '').strip()
        if counted and not (counted.isdigit() and int(counted) <= 100000):
            errors.append('Enter the number of boxes as a whole number.')
        counted = int(counted) if counted.isdigit() and int(counted) <= 100000 else 0
        photo = False
        upload = post.get('photo')
        if upload is not None and getattr(upload, 'filename', ''):
            data = upload.read()
            if len(data) > MAX_PHOTO:
                errors.append('The photo is too large (8 MB maximum).')
            else:
                photo = base64.b64encode(data)
        if is_drop and config.require_photo and not photo:
            errors.append('Take a photo of the delivered cargo.')
        signature = False
        sig = post.get('signature') or ''
        if sig.startswith('data:image/png;base64,'):
            try:
                raw = base64.b64decode(sig.split(',', 1)[1])
                if len(raw) > 600 * 1024:
                    errors.append('The signature is too large. Please sign again.')
                else:
                    signature = base64.b64encode(raw)
            except Exception:
                errors.append('The signature could not be read. Please sign again.')
        if is_drop and config.require_signature and not signature:
            errors.append('A signature is required.')
        if errors:
            return self._render_trip(driver, trip, errors=errors)
        vals = {'state': 'done', 'done_at': fields.Datetime.now(), 'proof_note': note or False, 'boxes_counted': counted}
        if not is_drop:
            Loader = request.env['fleetops.loader'].sudo()
            ticked = {int(i) for i in request.httprequest.form.getlist('loader') if i.isdigit()}
            crew = Loader.search([('company_id', '=', trip.company_id.id), ('id', 'in', list(ticked))])
            crew |= Loader._named(trip.company_id, post.get('loader_name'))
            vals['loader_ids'] = [(6, 0, crew.ids)]
        if is_drop:
            vals.update({'recipient_name': name or False, 'recipient_phone': phone or False,
                         'barcode': barcode or False, 'signature': signature or False})
        if photo:
            vals['photo'] = photo
        stop.write(vals)
        trip.message_post(body='%s %s at %s%s.' % (
            html_escape(driver.name), 'delivered' if is_drop else 'picked up', html_escape(stop.location_id.name),
            (' (received by %s)' % html_escape(name)) if name else ''))
        stop._alert_boxes()
        stop._after_change()
        trip.invalidate_recordset()
        msg = 'finished' if trip.status == 'delivered' else 'stopdone'
        return request.redirect('/fleet/driver/trip/%s?msg=%s' % (trip.id, msg))

    @http.route('/fleet/driver/trip/<int:trip_id>/stop/<int:stop_id>/fail', type='http', auth='user',
                website=True, methods=['POST'], csrf=True)
    def stop_fail(self, trip_id, stop_id, **post):
        driver, trip, stop = self._stop_ctx(trip_id, stop_id)
        if not trip:
            return request.not_found()
        if not stop or stop.state not in ('arrived', 'pending'):
            return request.redirect('/fleet/driver/trip/%s' % trip.id)
        reason, suggestion = post.get('reason'), post.get('suggestion')
        note = (post.get('fail_note') or '').strip()[:200]
        errors = []
        if reason not in dict(self.FAIL_REASONS):
            errors.append('Choose a reason.')
        if suggestion not in dict(self.SUGGESTIONS):
            errors.append('Choose what you suggest.')
        if reason == 'other' and not note:
            errors.append('Describe the problem.')
        if errors:
            return self._render_trip(driver, trip, errors=errors)
        stop.write({'state': 'failed_wait', 'fail_reason': reason, 'fail_suggestion': suggestion,
                    'fail_note': note or False, 'fail_at': fields.Datetime.now(), 'decision_note': False})
        stop._alert_failed()
        return request.redirect('/fleet/driver/trip/%s?msg=failed' % trip.id)

    @http.route('/fleet/driver/trip/<int:trip_id>/stop/<int:stop_id>/auto_skip', type='http', auth='user',
                website=True, methods=['POST'], csrf=True)
    def stop_auto_skip(self, trip_id, stop_id, **post):
        driver, trip, stop = self._stop_ctx(trip_id, stop_id)
        if not trip:
            return request.not_found()
        if not stop or stop.state != 'failed_wait' or not stop.fail_at:
            return request.redirect('/fleet/driver/trip/%s' % trip.id)
        if fields.Datetime.now() - stop.fail_at < timedelta(minutes=self.SKIP_AFTER_MIN):
            return self._render_trip(driver, trip, errors=['Please wait a little longer for your manager to reply.'])
        stop.write({'state': 'skipped', 'decision_note': 'Skipped by the driver after %d minutes without a reply.' % self.SKIP_AFTER_MIN})
        trip.message_post(body='%s skipped %s after %d minutes without a manager reply.' % (
            html_escape(driver.name), html_escape(stop.display_name), self.SKIP_AFTER_MIN))
        stop._close_problem_todos('The driver skipped the stop after %d minutes' % self.SKIP_AFTER_MIN)
        stop._after_change()
        trip.invalidate_recordset()
        return request.redirect('/fleet/driver/trip/%s?msg=%s' % (trip.id, 'finished' if trip.status == 'delivered' else 'skipped'))

    def _valid_coords(self, lat, lng):
        try:
            lat, lng = float(lat), float(lng)
        except (TypeError, ValueError):
            return None
        if not (-90 <= lat <= 90 and -180 <= lng <= 180) or (lat == 0 and lng == 0):
            return None
        return lat, lng

    @http.route('/fleet/driver/ping', type='http', auth='user', website=True, methods=['POST'], csrf=True)
    def driver_ping(self, lat=None, lng=None, **kw):
        driver = self._driver()
        coords = self._valid_coords(lat, lng)
        if not driver or not coords:
            return request.make_json_response({'ok': False})
        cfg = request.env['fleetops.proof.config']._for_company(driver.company_id)
        if cfg.tracking_mode != 'phone':
            return request.make_json_response({'ok': False, 'reason': 'tracking is off'})
        trip = request.env['fleetops.shipment'].sudo().search(
            [('driver_id', '=', driver.id), ('status', '=', 'in_transit')], limit=1)
        if not trip:
            return request.make_json_response({'ok': False, 'reason': 'no active trip'})
        trip.vehicle_id._record_ping(*coords)
        return request.make_json_response({'ok': True})

    @http.route('/fleet/track/ping', type='http', auth='public', methods=['POST'], csrf=False)
    def tracker_ping(self, **post):
        data = dict(post)
        data.update(request.httprequest.get_json(silent=True) or {})
        token = str(data.get('token') or '').strip()
        coords = self._valid_coords(data.get('lat'), data.get('lng'))
        if not token or not coords:
            return request.make_json_response({'ok': False}, status=400)
        cfg = request.env['fleetops.proof.config'].sudo().search([('tracker_token', '=', token)], limit=1)
        if not cfg and not allow_attempt('tracker_key', 30, 60):
            return request.make_json_response({'ok': False}, status=429)
        if not cfg or cfg.tracking_mode != 'tracker':
            return request.make_json_response({'ok': False}, status=403)
        vehicle = request.env['fleetops.vehicle'].sudo().search(
            [('license_plate', '=', str(data.get('plate') or '').strip()), ('company_id', '=', cfg.company_id.id)], limit=1)
        if not vehicle:
            return request.make_json_response({'ok': False, 'reason': 'unknown vehicle'}, status=404)
        vehicle._record_ping(*coords, source='tracker')
        return request.make_json_response({'ok': True})
