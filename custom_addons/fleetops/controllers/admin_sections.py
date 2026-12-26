"""The screens of /fleet/admin: which fields and buttons each one has. Nothing here gives any rights."""
import json

from odoo import fields
from odoo.exceptions import UserError

from ..models.role import NEEDS, SWITCHES
from ..models.shipment import CANCEL_REASONS
from .admin_engine import Act, Board, Rows, Section, picture, show

GREEN, BLUE, AMBER, RED, GREY = 'green', 'blue', 'amber', 'red', 'grey'


def own(env):
    return [('company_id', '=', env.company.id)]


def mine(rec):
    return [('company_id', '=', rec.env.company.id)]


def pick(name, label, records, value=None, required=True):
    return {'name': name, 'label': label, 'type': 'select', 'required': required,
            'value': value.id if value else '', 'options': [(r.id, r.display_name) for r in records]}


def text(name, label, required=False, value='', kind='text', placeholder=''):
    return {'name': name, 'label': label, 'type': kind, 'required': required, 'value': value, 'placeholder': placeholder}


# ---------------- routes ----------------
def settle_route(rec, vals):
    """Fill in distances that are missing, when every place of the route is on the map."""
    if 'stop_ids' in vals and any(not s.leg_km for s in rec._ordered_stops()[1:]) and not rec._missing_positions():
        rec._apply_route()


def use_stops(rec, vals):
    if not rec.id and not vals.get('stop_ids'):
        raise UserError("Add a pickup and a drop-off.")


def fill_in(rec, vals):
    """A new shipment without a vehicle or driver gets the best free ones."""
    use_stops(rec, vals)
    env = rec.env
    vehicle, driver = (env[model].browse(vals[name]) if vals.get(name) else rec[name] if name not in vals else env[model]
                       for name, model in (('vehicle_id', 'fleetops.vehicle'), ('driver_id', 'fleetops.driver')))
    if vehicle and driver:
        return None
    start, end = (vals[n] if n in vals else rec[n] for n in ('scheduled_start', 'expected_delivery'))
    if not (start and end):
        raise UserError("Fill in the start and the planned delivery.")
    stops = [c[2] for c in vals.get('stop_ids') or [] if c[0] == 0]
    weight = sum(s['weight'] for s in stops if s['kind'] == 'pickup') if stops else rec.weight
    place = env['fleetops.location'].browse(stops[0]['location_id']) if stops else rec.origin_id
    vehicle, driver, why = env['fleetops.matcher']._best(env.company, start, end, weight, place, vehicle, driver)
    vals.update(vehicle_id=vehicle.id, driver_id=driver.id)
    return 'Chosen for you. ' + why


def suggest(rec, answers):
    Matcher = rec.env['fleetops.matcher'].with_context(skip_shipment_id=rec.id)
    vehicle, driver, why = Matcher._best(rec.company_id, rec.scheduled_start, rec.expected_delivery, rec.weight, rec.origin_id)
    rec.write({'vehicle_id': vehicle.id, 'driver_id': driver.id})
    return 'Chosen for you. ' + why


def swap(rec, answers):
    """Another vehicle or driver for a trip that cannot leave. Whoever is free stays on it."""
    start, end = rec._window_from_now()
    Request = rec.env['fleetops.shipment.request'].with_context(skip_shipment_id=rec.id)
    Matcher = rec.env['fleetops.matcher'].with_context(skip_shipment_id=rec.id)
    keep = [v for v in rec.vehicle_id if v in Request._get_available_vehicles(v.vehicle_type, start, end, rec.company_id) and v.status == 'available']
    drivers = [d for d in rec.driver_id if d in Request._get_available_drivers(rec.vehicle_id.vehicle_type, start, end, rec.company_id)]
    vehicle, driver, _why = Matcher._best(rec.company_id, start, end, rec.weight, rec.origin_id, keep and keep[0] or None, drivers and drivers[0] or None)
    rec.write({'vehicle_id': vehicle.id, 'driver_id': driver.id})
    return 'Now with %s and %s.' % (vehicle.sudo().name, driver.sudo().name)


def route_values(rec):
    return {'has_map': bool(rec.id and rec._route_places())}


STOPS = Rows('stop_ids', 'Route', ['kind', 'location_id', 'weight', 'boxes', 'from_no', 'leg_km', 'note'], add='Add a stop',
             ordered=True, replace=True, start=2, more=('from_no', 'leg_km', 'note'),
             help='Where to pick up and where to deliver, in driving order. Distances are measured for you.')
KINDS = [('city', 'Within the city', [('delivery_type', '=', 'city')]), ('intercity', 'Between cities', [('delivery_type', '=', 'intercity')])]
STOP_LABELS = {'stop_ids.kind': 'What', 'stop_ids.location_id': 'Place', 'stop_ids.weight': 'Weight (kg)', 'stop_ids.leg_km': 'Km from last stop',
               'stop_ids.from_no': 'Cargo from stop no.'}


# ---------------- what lists show, with pictures ----------------
def route_of(rec):
    return '%s to %s' % (rec.origin_id.name or '?', rec.destination_id.name or '?')


def shipment_cards(records):
    return [{'rec': r, 'pic': picture(r.vehicle_id), 'title': route_of(r), 'sub': '%s · %s' % (r.name, r.customer_id.name or 'no customer'),
             'side': show(r, 'scheduled_start'), 'small': r.driver_id.name, 'badge': badge(r, 'status', SHIPMENT_STATUS)} for r in records]


def badge(rec, name, colours):
    return {'text': show(rec, name), 'style': colours.get(rec[name], GREY)} if rec[name] else None


def booking_cards(records):
    return [{'rec': r, 'pic': picture(r, r.vehicle_type), 'title': route_of(r), 'sub': '%s · %s' % (r.name, r.customer_id.name or ''),
             'side': show(r, 'estimated_cost'), 'small': show(r, 'scheduled_start'), 'badge': badge(r, 'status', REQUEST_STATUS)} for r in records]


def problem_cards(records):
    return [{'rec': r, 'pic': picture(r.shipment_id.vehicle_id), 'title': '%s: %s' % (r.location_id.name, show(r, 'fail_reason')),
             'sub': '%s · %s' % (r.shipment_id.name, r.shipment_id.driver_id.name), 'side': show(r, 'fail_at'),
             'badge': {'text': 'Waiting for you', 'style': RED} if r.state == 'failed_wait' else {'text': 'Solved', 'style': GREEN}} for r in records]


def on_road(env, name):
    trips = env['fleetops.shipment'].sudo().search([('company_id', '=', env.company.id), ('status', '=', 'in_transit')])
    return {t[name].id: t for t in trips}


def vehicle_cards(records):
    trips, types = on_road(records.env, 'vehicle_id'), dict(records._fields['vehicle_type'].selection)
    rows = []
    for r in records:
        trip = trips.get(r.id)
        state = ('On the road', AMBER) if trip else ('In the workshop', RED) if r.status == 'maintenance' else ('Free', GREEN)
        rows.append({'rec': r, 'pic': picture(r), 'title': r.name, 'sub': r.license_plate, 'badge': {'text': state[0], 'style': state[1]},
                     'facts': [('fa-balance-scale', '%s, up to %s kg' % (types.get(r.vehicle_type), show(r, 'max_weight_capacity'))),
                               ('fa-map-marker', 'Going to %s' % trip.destination_id.name) if trip else ('fa-user-o', r.driver_id.name or 'No usual driver')]})
    return rows


def driver_cards(records):
    trips = on_road(records.env, 'driver_id')
    rows = []
    for r in records:
        trip = trips.get(r.id)
        may = [label for name, label in (('can_drive_truck', 'truck'), ('can_drive_van', 'van'), ('can_drive_bike', 'motorcycle')) if r[name]]
        rows.append({'rec': r, 'pic': picture(r), 'title': r.name, 'sub': r.phone or 'No phone number', 'badge': {'text': 'On the road' if trip else 'Free', 'style': AMBER if trip else GREEN},
                     'facts': [('fa-id-card-o', 'Drives ' + ', '.join(may) if may else 'No vehicle type chosen')] + (
                         [('fa-truck', '%s, to %s' % (trip.vehicle_id.name, trip.destination_id.name))] if trip else [])})
    return rows


def crew_work(records):
    """{person: (pickups, boxes)} since the start of the month."""
    work = {}
    start = fields.Date.context_today(records).replace(day=1)
    for stop in records.env['fleetops.stop'].sudo().search([('loader_ids', 'in', records.ids), ('done_at', '>=', start), ('company_id', '=', records.env.company.id)]):
        for person in stop.loader_ids:
            pickups, boxes = work.get(person.id, (0, 0))
            work[person.id] = (pickups + 1, boxes + (stop.boxes_counted or stop.boxes))
    return work


def crew_cards(records):
    work = crew_work(records)
    return [{'rec': r, 'pic': picture(r), 'title': r.name, 'sub': show(r, 'job'), 'facts': [
        ('fa-map-marker', r.place_id.name or 'No fixed place'), ('fa-phone', r.phone or 'No phone number'),
        ('fa-cubes', '{:,} boxes in {} {} this month'.format(work[r.id][1], work[r.id][0], 'load' if work[r.id][0] == 1 else 'loads') if r.id in work else 'No loads this month')]} for r in records]


def customer_cards(records):
    return [{'rec': r, 'pic': picture(r), 'title': r.name, 'sub': r.phone or r.email or 'No phone or email', 'side': '%d shipment%s' % (r.shipment_count, '' if r.shipment_count == 1 else 's')
             if r.env.user._fleetops_can('trips') else '',
             'badge': {'text': 'Books online', 'style': GREEN} if r.user_id else None} for r in records]


def team_cards(records):
    colours = {'owner': BLUE, 'manager': GREEN, 'marketing': AMBER}
    return [{'rec': r, 'pic': picture(r), 'title': r.name, 'sub': r.login, 'side': '' if r.active else 'Cannot sign in',
             'badge': badge(r, 'fleetops_role', colours)} for r in records]


def job_when(job):
    if job.status == 'done':
        return 'Finished %s' % show(job, 'end_date')
    if job.status == 'in_progress':
        return 'Back %s' % show(job, 'end_date') if job.end_date else 'In the workshop'
    return 'Goes in %s' % show(job, 'start_date') if job.start_date else 'No date yet'


def job_cards(records):
    return [{'rec': r, 'pic': picture(r.vehicle_id), 'title': r.vehicle_id.name, 'sub': r.name, 'side': job_when(r), 'small': show(r, 'cost') if r.cost else '',
             'badge': badge(r, 'status', JOB_STATUS)} for r in records]


def check_cards(records):
    return [{'rec': r, 'pic': picture(r.vehicle_id), 'title': r.vehicle_id.name, 'sub': '%s · %s' % (r.driver_id.name, r.shipment_id.sudo().name or 'no trip'),
             'side': show(r, 'date'), 'small': 'Waiting for you' if blocked(r) else '', 'badge': badge(r, 'result', {'ok': GREEN, 'issues': AMBER, 'blocked': RED})} for r in records]


def service_board(env):
    """Every vehicle and how much of the way to its next service is behind it."""
    today, rows = fields.Date.context_today(env.user), []
    busy = {j.vehicle_id.id: j for j in env['fleetops.maintenance'].search(own(env) + [('status', 'in', ('planned', 'in_progress'))], order='start_date desc')}
    for v in env['fleetops.vehicle'].search(own(env), order='name', limit=60):
        parts, used = [], 0
        if v.next_service_date:
            days = (v.next_service_date - today).days
            whole = max((v.next_service_date - v.last_service_date).days, 1)
            used = max(used, 1 - days / whole)
            parts.append('in %d days' % days if days > 0 else 'today' if not days else '%d days late' % -days)
        if v.next_service_km:
            km = v.next_service_km - v.odometer_km
            used = max(used, 1 - km / v.maint_interval_km)
            parts.append('in {:,.0f} km'.format(km) if km > 0 else '{:,.0f} km late'.format(-km))
        job = busy.get(v.id)
        rows.append({'vehicle': v, 'pic': picture(v), 'used': round(min(max(used, 0), 1) * 100), 'text': ' or '.join(parts), 'plan': bool(parts), 'job': job,
                     'style': 'red' if used >= 1 else 'amber' if used >= 0.85 else 'green'})
    return {'board': sorted(rows, key=lambda r: (not r['plan'], -r['used'], r['vehicle'].name))}


def total(env, model, domain, name):
    currency = env['fleetops.proof.config']._for_company(env.company).currency_id
    return currency.format(env[model]._read_group(own(env) + domain, [], [name + ':sum'])[0][0] or 0)


def month_start(env):
    return fields.Date.context_today(env.user).replace(day=1)


# ---------------- requests ----------------
def approve(rec, answers):
    rec.action_approve()   # explains when nothing is free
    wizard = rec.env['fleetops.shipment.request.approve'].create({
        'request_id': rec.id, 'vehicle_id': int(answers['vehicle']), 'driver_id': int(answers['driver'])})
    result = wizard.action_confirm()
    rec.shipment_id.action_confirm()   # one yes is enough: the driver sees the trip at once
    return result


def ask_approve(rec):
    args = (rec.vehicle_type, rec.scheduled_start, rec.expected_delivery, rec.company_id)
    vehicles = rec._get_available_vehicles(*args).filtered(
        lambda v: not v.max_weight_capacity or v.max_weight_capacity >= rec.weight)
    if rec.preferred_vehicle_id:
        vehicles &= rec.preferred_vehicle_id
    Matcher = rec.env['fleetops.matcher']
    vehicles = Matcher._vehicles(vehicles, rec.weight, rec.scheduled_start, rec.origin_id)
    # A vehicle that another waiting booking asks for comes last, so that one click does not take it away
    wanted = rec.search([('status', '=', 'submitted'), ('id', '!=', rec.id), ('preferred_vehicle_id', 'in', [v.id for v, _why in vehicles]),
                         ('scheduled_start', '<', rec.expected_delivery), ('expected_delivery', '>', rec.scheduled_start)]).preferred_vehicle_id
    vehicles = [row for row in vehicles if row[0] not in wanted] + [(v, 'another booking asks for it') for v, _why in vehicles if v in wanted]
    best = vehicles[0][0] if vehicles else None
    drivers = Matcher._drivers(rec._get_available_drivers(*args), best, rec.scheduled_start)
    wish = rec.wished_driver_id
    if wish in [d for d, _why in drivers]:
        drivers = [(d, 'the customer asked for this driver') for d, _why in drivers if d == wish] + [row for row in drivers if row[0] != wish]
    ask = ranked('driver', 'Driver', drivers)
    if wish and wish not in [d for d, _why in drivers]:
        ask['hint'] = 'The customer asked for %s, who is not free then.' % wish.sudo().name
    return [ranked('vehicle', 'Vehicle', vehicles), ask]


def ranked(name, label, rows):
    return {'name': name, 'label': label, 'type': 'select', 'required': True, 'value': rows[0][0].id if rows else '',
            'options': [(r.id, '%s (%s)' % (r.sudo().display_name, why) if why else r.sudo().display_name) for r, why in rows],
            'hint': 'The first one fits best.' if len(rows) > 1 else ''}


REQUEST_STATUS = {'submitted': AMBER, 'approved': GREEN, 'rejected': RED, 'cancelled': GREY}
requests = Section(
    'requests', 'Bookings', 'fleetops.shipment.request', ['name', 'customer_id', 'origin_id', 'destination_id', 'delivery_type', 'scheduled_start', 'estimated_cost', 'status'],
    icon='fa-inbox', filters=KINDS, menu='Shipments', cards=booking_cards,
    board=Board('status', [('submitted', 'To approve', AMBER, None), ('approved', 'Approved', GREEN, None), ('rejected', 'Declined', RED, None)], last=('approved', 'rejected'), order='scheduled_start, id'), waiting='waiting', intro='What customers ask for. Approve a booking and it becomes a shipment.',
    domain=own, order='create_date desc', search=['name', 'customer_id.name', 'origin_id.name', 'destination_id.name'],
    tabs=[('waiting', 'To approve', [('status', '=', 'submitted')]), ('approved', 'Approved', [('status', '=', 'approved')]),
          ('closed', 'Closed', [('status', 'in', ('rejected', 'cancelled'))])],
    form=[('Booking', ['customer_id', 'scheduled_start', 'expected_delivery', 'vehicle_type', 'preferred_vehicle_id', 'wished_driver_id', 'notes'], None)],
    rows=[STOPS], labels=dict(STOP_LABELS, estimated_cost='Price', name='Number'), badges={'status': REQUEST_STATUS},
    options={'customer_id': mine, 'preferred_vehicle_id': mine, 'wished_driver_id': mine},
    locked=lambda r: bool(r.id and r.status != 'submitted'), before_save=use_stops, after_save=settle_route,
    count=lambda env: env['fleetops.shipment.request'].search_count(own(env) + [('status', '=', 'submitted')]),
    extra='fleetops.admin_request_extra', values=route_values, history=True, empty='No bookings here.',
    actions=[
        Act('approve', 'Approve', approve, when=lambda r: r.status == 'submitted', style='primary', ask=ask_approve),
        Act('reject', 'Reject', lambda r, a: r.action_reject(), when=lambda r: r.status == 'submitted', style='outline-danger',
            confirm='Reject this booking? The customer sees it as rejected.'),
        Act('distances', 'Measure the route again', lambda r, a: r.action_calculate_distances() and 'Distances updated.', when=lambda r: r.status == 'submitted'),
    ])


# ---------------- shipments ----------------
def record_payment(rec, answers):
    rec.env['fleetops.payment'].create({
        'shipment_id': rec.id, 'amount': answers['amount'], 'method': answers['method'],
        'date': fields.Date.to_date(answers['date']) or fields.Date.context_today(rec), 'reference': answers['reference']})
    return 'Payment recorded.'


def ask_payment(rec):
    methods = [m for m in rec.env['fleetops.payment']._fields['method'].selection if m[0] not in ('online', 'refund')]
    return [dict(text('amount', 'Amount', True, '%.2f' % max(rec.balance, 0)), type='number'),
            {'name': 'method', 'label': 'How', 'type': 'select', 'required': True, 'value': methods[0][0], 'options': methods},
            text('date', 'Date', True, str(fields.Date.context_today(rec)), 'date'), text('reference', 'Reference')]


def cancel_shipment(rec, answers):
    rec.env['fleetops.shipment.cancel'].create(
        {'shipment_id': rec.id, 'reason': answers['reason'], 'note': answers['note']}).action_confirm_cancel()
    return 'Shipment cancelled.'


def free(field):
    def domain(rec):
        if rec.id:
            return [('id', 'in', rec['available_%s_ids' % field[:-3]].ids)] if rec.expected_delivery else mine(rec)
        return mine(rec) + ([('status', '!=', 'maintenance')] if field == 'vehicle_id' else [])
    return domain


def shipment_locked(rec):
    if not rec.id or rec.status in ('draft', 'confirmed'):
        return False
    if rec.status == 'in_transit':
        return {'customer_id', 'vehicle_id', 'driver_id', 'scheduled_start', 'stop_ids'}
    if rec.status == 'delivered':
        return {'customer_id', 'vehicle_id', 'driver_id', 'scheduled_start', 'expected_delivery', 'stop_ids'}
    return True


def shipment_values(rec):
    if not rec.id:
        return {}
    done = rec._ordered_stops()
    return dict(route_values(rec), problem=rec._start_problem() if rec.status == 'confirmed' else '', payments=rec.payment_ids, costs=rec.expense_ids, proofs=done.filtered(
        lambda s: s.state != 'pending' or s.fail_reason or s.loader_ids), checks=rec.env['fleetops.inspection'].search([('shipment_id', '=', rec.id)]))


def shipment_steps(rec):
    names = [('Planned', 'fa-pencil'), ('Confirmed', 'fa-check'), ('On the road', 'fa-truck'), ('Delivered', 'fa-flag-checkered')]
    order = ['draft', 'confirmed', 'in_transit', 'delivered']
    return (names, order.index(rec.status)) if rec.status in order else None


SHIPMENT_STATUS = {'draft': GREY, 'confirmed': BLUE, 'in_transit': AMBER, 'delivered': GREEN, 'cancelled': RED}
shipments = Section(
    'shipments', 'Shipments', 'fleetops.shipment', ['name', 'customer_id', 'origin_id', 'destination_id', 'boxes', 'vehicle_id', 'driver_id', 'scheduled_start', 'status'],
    icon='fa-cube', filters=KINDS, menu='Shipments', cards=shipment_cards,
    board=Board('status', [('draft', 'Planned', GREY, None), ('confirmed', 'Confirmed', BLUE, 'confirm'), ('in_transit', 'On the road', AMBER, 'start'), ('delivered', 'Delivered', GREEN, 'delivered')],
                last=('delivered',), order='scheduled_start, id'), steps=shipment_steps, domain=own, order='scheduled_start desc, id desc', tab_order={'open': 'scheduled_start, id'},
    search=['name', 'customer_id.name', 'vehicle_id.name', 'driver_id.name', 'origin_id.name', 'destination_id.name'],
    tabs=[('open', 'Now and next', [('status', 'in', ('draft', 'confirmed', 'in_transit'))]), ('road', 'On the road', [('status', '=', 'in_transit')]),
          ('delivered', 'Delivered', [('status', '=', 'delivered')]), ('cancelled', 'Cancelled', [('status', '=', 'cancelled')])],
    form=[('Trip', ['customer_id', 'scheduled_start', 'expected_delivery', 'vehicle_id', 'driver_id'], None),
          ('Late charge', ['overrun_waived', 'overrun_waive_reason'], lambda r: r.id and r.status == 'delivered')],
    rows=[STOPS], labels=dict(STOP_LABELS, name='Number', scheduled_start='Start', expected_delivery='Planned delivery'), required=['customer_id', 'expected_delivery'], optional=['vehicle_id', 'driver_id'],
    options={'customer_id': mine, 'vehicle_id': free('vehicle_id'), 'driver_id': free('driver_id')},
    hints={'vehicle_id': 'Leave both empty and the best free ones are chosen for you.'},
    badges={'status': SHIPMENT_STATUS}, locked=shipment_locked, before_save=fill_in, after_save=settle_route,
    extra='fleetops.admin_shipment_extra', values=shipment_values, history=True, empty='No shipments here.',
    delete=lambda r: r.status == 'draft' or (r.status == 'cancelled' and r.can_reopen),
    actions=[
        Act('confirm', 'Confirm', lambda r, a: r.action_confirm(), when=lambda r: r.status == 'draft', style='primary'),
        Act('start', 'Start the trip', lambda r, a: r.action_in_transit(), when=lambda r: r.status == 'confirmed' and not r._start_problem(), style='primary',
            confirm='Start this trip? Vehicle, driver and route can no longer be changed.'),
        Act('swap', 'Use a free vehicle and driver', swap, when=lambda r: r.status == 'confirmed' and r._start_problem(), style='primary'),
        Act('delivered', 'Mark as delivered', lambda r, a: r.action_delivered(), when=lambda r: r.status == 'in_transit', style='primary',
            confirm='Mark this shipment as delivered? This cannot be undone.'),
        Act('pay', 'Record a payment', record_payment, when=lambda r: r.status != 'cancelled' and r.balance > 0.005, ask=ask_payment, switch='money_edit'),
        Act('suggest', 'Choose vehicle and driver for me', suggest, when=lambda r: r.status == 'draft'),
        Act('order', 'Suggest the shortest order', lambda r, a: r.action_suggest_order(), when=lambda r: r.status in ('draft', 'confirmed') and len(r.stop_ids) > 2),
        Act('distances', 'Measure the route again', lambda r, a: r.action_calculate_distances() and 'Distances updated.',
            when=lambda r: r.status in ('draft', 'confirmed')),
        Act('cancel', 'Cancel shipment', cancel_shipment, when=lambda r: r.status in ('draft', 'confirmed'), style='outline-danger',
            ask=lambda r: [{'name': 'reason', 'label': 'Reason', 'type': 'select', 'required': True, 'value': '', 'options': CANCEL_REASONS},
                           text('note', 'Details', kind='textarea')]),
        Act('reopen', 'Reopen', lambda r, a: r.action_reopen(), when=lambda r: r.can_reopen, role='owner'),
    ])


# ---------------- problems on the road ----------------
def decide(method):
    def run(rec, answers):
        if answers.get('note'):
            rec.sudo().decision_note = answers['note']
        getattr(rec, method)()
        return 'The driver sees your decision now.'
    return run


def ask_note(rec):
    return [text('note', 'Message to the driver (optional)')]


waiting = lambda r: r.state == 'failed_wait'   # noqa: E731
issues = Section(
    'issues', 'Problems', 'fleetops.stop', ['shipment_id', 'location_id', 'fail_reason', 'fail_suggestion', 'fail_at', 'state'],
    one='Delivery problem', icon='fa-exclamation-triangle', menu='Shipments', create=False, cards=problem_cards, waiting='waiting',
    intro='A driver could not deliver. Say what should happen and the driver sees it at once.',
    domain=lambda env: own(env) + [('fail_reason', '!=', False), ('shipment_id', '!=', False)], order='fail_at desc', search=['shipment_id.name', 'location_id.name'],
    tabs=[('waiting', 'Waiting for you', [('state', '=', 'failed_wait')]), ('all', 'All', [])],
    form=[('What happened', ['shipment_id', 'kind', 'location_id', 'fail_reason', 'fail_suggestion', 'fail_note', 'fail_at', 'photo'], None),
          ('Decision', ['decision_note', 'decided_by', 'decided_at'], lambda r: r.decided_at)],
    locked=lambda r: True, badges={'state': {'failed_wait': RED, 'done': GREEN, 'skipped': GREY, 'returned': GREY, 'pending': BLUE, 'arrived': BLUE}},
    count=lambda env: env['fleetops.stop'].search_count(own(env) + [('state', '=', 'failed_wait')]),
    empty='No delivery problems. Good.', labels={'fail_at': 'Reported', 'state': 'Now'}, export=False,
    actions=[Act('wait', 'Wait there', decide('action_decide_wait'), when=waiting, ask=ask_note),
             Act('retry', 'Come back later', decide('action_decide_retry'), when=waiting, ask=ask_note),
             Act('skip', 'Skip this stop', decide('action_decide_skip'), when=waiting, ask=ask_note),
             Act('return', 'Return the cargo', decide('action_decide_return'), when=waiting, ask=ask_note)])


# ---------------- fleet ----------------
def year_back(rec):
    return fields.Date.subtract(fields.Date.context_today(rec), months=12)


def driver_results(rec):
    Insight = rec.env['fleetops.insight'].sudo()
    return Insight._summary(Insight._trips(year_back(rec), [('driver_id', '=', rec.id)])) if rec.id else None


vehicles = Section(
    'vehicles', 'Vehicles', 'fleetops.vehicle', ['name', 'license_plate', 'vehicle_type', 'driver_id', 'max_weight_capacity', 'odometer_km', 'next_service_date', 'status'],
    icon='fa-truck', menu='Vehicles', cards=vehicle_cards, look='grid', domain=own, order='name', search=['name', 'license_plate', 'driver_id.name'],
    form=[('Vehicle', ['photo', 'name', 'license_plate', 'vehicle_type', 'max_weight_capacity', 'driver_id', 'status'], None),
          ('Price', ['daily_rate', 'hourly_rate', 'fuel_efficiency'], None),
          ('Service plan', ['odometer_km', 'last_service_date', 'last_service_km', 'maint_interval_months', 'maint_interval_days', 'maint_interval_km',
                            'maint_km_warning', 'maint_duration_days'], None)],
    options={'driver_id': mine}, hints={'maint_interval_months': 'A service is planned on its own when either the time or the distance is reached.'},
    rows=[Rows('part_ids', 'Parts to watch', ['name', 'interval_months', 'interval_km', 'last_replaced_date', 'last_replaced_km'], add='Add a part',
               help='For example tyres or brake pads. Due parts are added to the next service.')],
    badges={'status': {'available': GREEN, 'in_transit': AMBER, 'maintenance': RED}}, extra='fleetops.admin_vehicle_extra', values=lambda r: {'fuel': (r.env['fleetops.insight'].sudo()._fuel(year_back(r), r) or [None])[0] if r.id else None},
    delete=lambda r: not r.shipment_count and not r.maintenance_ids and not r.expense_ids, empty='No vehicles yet. Add your first one.')

drivers = Section(
    'drivers', 'Drivers', 'fleetops.driver', ['name', 'phone', 'license_number', 'can_drive_truck', 'can_drive_van', 'can_drive_bike', 'is_available'],
    icon='fa-id-card-o', menu='People', cards=driver_cards, look='grid', domain=own, order='name', search=['name', 'phone', 'license_number'],
    form=[('Driver', ['photo', 'name', 'phone', 'email', 'license_number'], None), ('May drive', ['can_drive_truck', 'can_drive_van', 'can_drive_bike'], None),
          ('Login', ['user_id'], lambda r: r.id)],
    locked=lambda r: {'user_id'}, labels={'is_available': 'Free now', 'user_id': 'Signs in as', 'license_number': 'Licence number'},
    hints={'user_id': 'Empty: invite this person under Team, with the same email address.'},
    extra='fleetops.admin_driver_extra', values=lambda r: {'results': driver_results(r)}, delete=lambda r: not r.shipment_count and not r.user_id, empty='No drivers yet.')

crew = Section(
    'crew', 'Loading crew', 'fleetops.loader', ['name', 'job', 'place_id', 'shift', 'phone', 'since'], one='Crew member', icon='fa-cubes', menu='People', cards=crew_cards, look='grid',
    domain=own, order='name', search=['name', 'phone', 'place_id.name'], tabs=[('all', 'Everybody', [])] + [(k, label, [('job', '=', k)]) for k, label in (
        ('loader', 'Loaders'), ('leader', 'Team leaders'), ('forklift', 'Forklift drivers'), ('keeper', 'Warehouse keepers'))],
    form=[('Person', ['photo', 'name', 'job', 'phone'], None), ('Work', ['place_id', 'shift', 'since', 'note'], None)],
    hints={'place_id': 'Drivers see the people of this place first.', 'shift': 'For example: Sunday to Friday, 7 am to 3 pm'}, labels={'job': 'Does what', 'note': 'Good to know'},
    extra='fleetops.admin_crew_extra', values=lambda r: {'work': crew_work(r).get(r.id, (0, 0)) if r.id else None, 'loads': r.env['fleetops.stop'].sudo().search(
        [('loader_ids', 'in', r.ids), ('company_id', '=', r.env.company.id)], order='done_at desc', limit=20) if r.id else []},
    intro='The people who load your vehicles. Drivers tick them at every pickup, so you know who loaded what.', empty='Nobody yet. Add the people who load your vehicles.',
    actions=[Act('hide', 'Remove', lambda r, a: r.write({'active': False}) and '/fleet/admin/crew', style='outline-danger',
                 confirm='Remove this person from the list? Old trips keep the name.')])

JOB_STATUS = {'planned': BLUE, 'in_progress': AMBER, 'done': GREEN, 'cancelled': GREY}
JOB_STEPS = [('Planned', 'fa-calendar'), ('In the workshop', 'fa-wrench'), ('Finished', 'fa-check')]
maintenance = Section(
    'maintenance', 'Service and repairs', 'fleetops.maintenance', ['name', 'vehicle_id', 'maintenance_type', 'start_date', 'end_date', 'cost', 'status'],
    one='Service or repair', icon='fa-wrench', menu='Vehicles', cards=job_cards,
    board=Board('status', [('planned', 'Planned', BLUE, None), ('in_progress', 'In the workshop', AMBER, 'start'), ('done', 'Finished', GREEN, 'done')], last=('done',), order='start_date, id'), above='fleetops.admin_service_board', above_values=service_board, domain=own,
    intro='Which vehicle needs the workshop, and when. A vehicle in the workshop cannot be booked.',
    steps=lambda r: (JOB_STEPS, ['planned', 'in_progress', 'done'].index(r.status)) if r.status != 'cancelled' else None, order='start_date desc, id desc', search=['name', 'vehicle_id.name', 'description'],
    tabs=[('open', 'Now and next', [('status', 'in', ('planned', 'in_progress'))]), ('done', 'Finished', [('status', '=', 'done')]), ('all', 'All', [])],
    form=[('What has to be done', ['vehicle_id', 'maintenance_type', 'name', 'description'], None), ('When and how much', ['start_date', 'end_date', 'cost'], None),
          ('Parts to replace', ['part_ids'], lambda r: r.id and r.vehicle_id.part_ids)],
    options={'vehicle_id': mine, 'part_ids': lambda r: [('vehicle_id', '=', r.vehicle_id.id)]},
    locked=lambda r: bool(r.id and r.status in ('done', 'cancelled')), history=True,
    labels={'name': 'In a few words', 'maintenance_type': 'What kind', 'description': 'Details for the workshop', 'start_date': 'Goes to the workshop', 'end_date': 'Is back', 'part_ids': 'New parts'},
    hints={'name': 'For example: Oil change', 'cost': 'Fill this in when the bill is there. It counts in your reports.'},
    badges={'status': JOB_STATUS}, empty='No vehicle needs the workshop.',
    actions=[Act('start', 'It is in the workshop now', lambda r, a: r.action_start(), when=lambda r: r.status == 'planned', style='primary'),
             Act('done', 'The work is finished', lambda r, a: r.action_done(), when=lambda r: r.status == 'in_progress', style='primary'),
             Act('cancel', 'Cancel this', lambda r, a: r.action_cancel(), when=lambda r: r.status in ('planned', 'in_progress'), style='outline-danger',
                 confirm='Cancel this visit to the workshop?')])


def override(rec, answers):
    rec.override_reason = answers['reason']
    rec.action_override()
    return 'The trip may start.'


blocked = lambda r: r.result == 'blocked' and r.decision == 'pending'   # noqa: E731
inspections = Section(
    'inspections', 'Vehicle checks', 'fleetops.inspection', ['vehicle_id', 'driver_id', 'shipment_id', 'date', 'odometer_km', 'result', 'decision'],
    icon='fa-check-square-o', menu='Vehicles', cards=check_cards, create=False, domain=own, order='id desc', search=['vehicle_id.name', 'driver_id.name', 'shipment_id.name'],
    tabs=[('all', 'All', []), ('blocked', 'Waiting for you', [('result', '=', 'blocked'), ('decision', '=', 'pending')])],
    intro='What drivers found before their trips.',
    form=[('Check', ['vehicle_id', 'driver_id', 'shipment_id', 'date', 'odometer_km', 'issue_summary'], None),
          ('Decision', ['override_reason', 'decided_by', 'decided_at'], lambda r: r.decided_at)],
    rows=[Rows('line_ids', 'Checklist', ['item_name', 'critical', 'ok', 'note'], locked=lambda r: True)], locked=lambda r: True,
    badges={'result': {'ok': GREEN, 'issues': AMBER, 'blocked': RED}, 'decision': {'pending': RED}},
    count=lambda env: env['fleetops.inspection'].search_count(own(env) + [('result', '=', 'blocked'), ('decision', '=', 'pending')]),
    labels={'line_ids.item_name': 'Item', 'line_ids.ok': 'Fine'}, empty='No checks yet.',
    actions=[Act('override', 'Allow the trip anyway', override, when=blocked, style='outline-danger', ask=lambda r: [text('reason', 'Why is it safe?', True)]),
             Act('reassign', 'Take the vehicle out of service', lambda r, a: r.action_reassign(), when=blocked, style='primary',
                 confirm='Take this vehicle out of service and open a repair job? You then choose another vehicle for the trip.'),
             Act('repair', 'Open a repair job', lambda r, a: r.action_create_repair_job(), when=lambda r: r.result != 'ok')])

documents = Section(
    'documents', 'Documents', 'fleetops.document', ['name', 'number', 'expiry_date', 'days_left', 'status'], icon='fa-file-text-o', menu='Vehicles',
    domain=own, order='expiry_date, id', search=['name', 'number'], intro='Insurance, permits and licences. You are reminded before they run out.',
    form=[('Document', ['doc_type', 'vehicle_id', 'driver_id', 'number', 'issue_date', 'expiry_date', 'file', 'note'], None)],
    options={'vehicle_id': mine, 'driver_id': mine}, hints={'vehicle_id': 'Choose a vehicle or a driver, not both.'},
    badges={'status': {'valid': GREEN, 'soon': AMBER, 'expired': RED}}, delete=lambda r: True, empty='No documents yet.')


# ---------------- money ----------------
invoices = Section(
    'invoices', 'Invoices', 'fleetops.shipment', ['name', 'customer_id', 'pod_delivered_at', 'final_cost', 'amount_paid', 'balance', 'payment_state'],
    icon='fa-money', menu='Money', create=False, opens='shipments',
    summary=lambda env: [('Still to be paid', total(env, 'fleetops.shipment', [('status', '=', 'delivered')], 'balance'), ''),
                         ('Delivered this month', total(env, 'fleetops.shipment', [('status', '=', 'delivered'), ('pod_delivered_at', '>=', month_start(env))], 'final_cost'), 'with tax')], domain=lambda env: own(env) + [('status', '=', 'delivered')], order='pod_delivered_at desc',
    search=['name', 'customer_id.name'], intro='Every delivered shipment has an invoice. Open one to print it or to record a payment.',
    tabs=[('unpaid', 'To be paid', [('payment_state', '!=', 'paid')]), ('paid', 'Paid', [('payment_state', '=', 'paid')]), ('all', 'All', [])],
    labels={'name': 'Shipment', 'pod_delivered_at': 'Delivered', 'final_cost': 'Total', 'amount_paid': 'Paid', 'payment_state': 'Payment'},
    badges={'payment_state': {'unpaid': RED, 'partial': AMBER, 'paid': GREEN}}, empty='Nothing here.')


def void_payment(rec, answers):
    rec._void(answers['reason'])
    return 'The payment is cancelled.'


payments = Section(
    'payments', 'Payments', 'fleetops.payment', ['date', 'shipment_id', 'amount', 'method', 'reference', 'state'], icon='fa-money', menu='Money',
    create=False, domain=own, order='date desc, id desc', search=['shipment_id.name', 'reference'], intro='Money that came in. Record a payment on the page of the shipment.',
    summary=lambda env: [(label, total(env, 'fleetops.payment', [('state', '!=', 'void'), ('date', '>=', since)], 'amount'), '') for label, since in (
        ('Received this month', month_start(env)), ('Received this year', month_start(env).replace(month=1)))],
    form=[('Payment', ['shipment_id', 'amount', 'method', 'date', 'reference', 'note', 'recorded_by'], None),
          ('Cancelled', ['void_reason', 'voided_by'], lambda r: r.state == 'void')],
    locked=lambda r: True, badges={'state': {'recorded': GREEN, 'void': RED}}, title=lambda r: 'Payment for %s' % r.shipment_id.name,
    empty='No payments yet.', actions=[
        Act('void', 'Cancel this payment', void_payment, when=lambda r: r.state != 'void' and not r.transaction_id, role='owner', style='outline-danger',
            ask=lambda r: [text('reason', 'Reason', True)])])

costs = Section(
    'costs', 'Costs', 'fleetops.expense', ['date', 'name', 'driver_id', 'shipment_id', 'amount', 'state'], one='Cost', icon='fa-tint', menu='Money', domain=own, waiting='check',
    intro='Drivers pay for fuel, tolls and parking on the road and send you the receipt. Say yes when the amount is right. Approved costs count in your reports.',
    summary=lambda env: [(label, total(env, 'fleetops.expense', [('state', '=', state), ('date', '>=', since)], 'amount'), '') for label, state, since in (
        ('Waiting for your yes', 'submitted', '2000-01-01'), ('Approved this month', 'approved', month_start(env)))],
    order='date desc, id desc', search=['vehicle_id.name', 'driver_id.name', 'shipment_id.name', 'note'],
    tabs=[('check', 'Waiting for your yes', [('state', '=', 'submitted')]), ('approved', 'Approved', [('state', '=', 'approved')]), ('rejected', 'Rejected', [('state', '=', 'rejected')])],
    filters=[(k, label, [('category', '=', k)]) for k, label in (('fuel', 'Fuel'), ('toll', 'Toll'), ('parking', 'Parking'), ('repair', 'Repairs'), ('fine', 'Fines'), ('food', 'Driver allowance'), ('other', 'Other'))],
    form=[('Cost', ['vehicle_id', 'driver_id', 'shipment_id', 'category', 'date', 'amount', 'currency_id', 'litres', 'odometer_km', 'receipt', 'note'], None)],
    labels={'category': 'What for', 'odometer_km': 'Km on the clock'}, extra='fleetops.admin_cost_extra', values=lambda r: {'cost_checks': r._checks() if r.id else []},
    hints={'litres': 'For fuel. With the odometer you see how far the vehicle went per litre.'},
    options={'vehicle_id': mine, 'driver_id': mine, 'shipment_id': lambda r: mine(r) + [('status', 'in', ('in_transit', 'delivered'))]},
    locked=lambda r: bool(r.id and r.state != 'submitted'), badges={'state': {'submitted': AMBER, 'approved': GREEN, 'rejected': RED}},
    count=lambda env: env['fleetops.expense'].search_count(own(env) + [('state', '=', 'submitted')]),
    delete=lambda r: r.state != 'approved', empty='No costs here. Drivers can send fuel and other costs from their phone.',
    actions=[Act('approve', 'Approve', lambda r, a: r.action_approve(), when=lambda r: r.state != 'approved', style='primary'),
             Act('reject', 'Reject', lambda r, a: r.action_reject(), when=lambda r: r.state != 'rejected', style='outline-danger')])


# ---------------- people ----------------
customers = Section(
    'customers', 'Customers', 'fleetops.customer', ['name', 'phone', 'email', 'shipment_count', 'user_id'], icon='fa-users', menu='Customers', cards=customer_cards, also=('marketing',), domain=own,
    order='name', search=['name', 'phone', 'email'], form=[('Customer', ['name', 'phone', 'email', 'address', 'user_id', 'no_news'], None)],
    locked=lambda r: {'user_id'}, labels={'user_id': 'Signs in as', 'shipment_count': 'Shipments'}, history=True, extra='fleetops.admin_customer_extra',
    delete=lambda r: not r.shipment_count and not r.user_id, empty='No customers yet.',
    actions=[Act('invite', 'Make an invitation link', lambda r, a: r.action_send_invitation(), when=lambda r: not r.user_id, style='primary'),
             Act('erase', 'Erase personal data', lambda r, a: r.action_erase_personal_data() and 'The personal data is erased.', role='owner', style='outline-danger',
                 confirm="Erase this customer's personal data for good? Shipments and amounts stay. This cannot be undone.")])

INVITE_BADGE = {'state': {'pending': AMBER, 'used': GREEN}}
customer_invites = Section(
    'customer-invites', 'Customer invitations', 'fleetops.customer.invite', ['name', 'email', 'expires_at', 'state'], one='Invitation', icon='fa-envelope-o',
    menu='Customers', also=('marketing',), domain=own, order='create_date desc', search=['name', 'email'], form=[('Invitation', ['name', 'email', 'expires_at'], None)],
    locked=lambda r: bool(r.id), extra='fleetops.admin_link_extra', title=lambda r: 'Invitation for %s' % (r.name or r.email or 'a customer'),
    delete=lambda r: r.state == 'pending', badges=INVITE_BADGE, export=False, empty='No invitations yet.',
    intro='A customer opens the link, chooses a password and can then book online.')

team = Section(
    'team', 'Team', 'res.users', ['name', 'login', 'fleetops_role', 'active'], one='Team member', icon='fa-user-circle-o', menu='People', cards=team_cards, role='owner', create=False,
    domain=lambda env: [('share', '=', False), ('company_ids', 'in', env.company.id), ('fleetops_role', 'not in', ('customer', False)),
                        ('id', 'not in', [env.ref('base.user_root').id, env.ref('base.user_admin').id])],
    context={'active_test': False}, order='name', search=['name', 'login'], export=False,
    form=[('Person', ['name', 'login', 'fleetops_role', 'active'], None)], locked=lambda r: {'name', 'login'},
    labels={'login': 'Email', 'fleetops_role': 'Role', 'active': 'Can sign in'}, hidden_options={'fleetops_role': {'customer'}},
    intro='Managers run the daily work. Marketing sees customers, ratings and delivery results, but no money. Drivers see only their own trips. Only owners see this page, the subscription and the payment settings.', empty='No team members yet.')

team_invites = Section(
    'team-invites', 'Team invitations', 'fleetops.team.invitation', ['name', 'email', 'fleetops_role', 'expires_at', 'state'], one='Invitation',
    icon='fa-envelope-o', menu='People', role='owner', domain=own, order='create_date desc', search=['name', 'email'], export=False,
    form=[('Invitation', ['name', 'email', 'fleetops_role', 'expires_at'], None)], locked=lambda r: bool(r.id), extra='fleetops.admin_link_extra',
    title=lambda r: 'Invitation for %s' % (r.name or r.email), delete=lambda r: r.state == 'pending', badges=INVITE_BADGE, empty='No invitations yet.')



# ---------------- roles the owner makes ----------------
def role_cards(records):
    return [{'rec': r, 'pic': picture(r), 'title': r.name, 'sub': r.note or '', 'side': '%d of %d switched on' % (len(r._switched_on()), len(SWITCHES)),
             'small': '%d %s' % (len(r.sudo().user_ids), 'person' if len(r.sudo().user_ids) == 1 else 'people')} for r in records]


roles = Section(
    'roles', 'Roles', 'fleetops.role', ['name', 'note'], one='Role', icon='fa-shield', menu='People', role='owner', cards=role_cards, domain=own, order='name', search=['name', 'note'], export=False,
    form=[('Role', ['name', 'note'], None)] + [(part, ['can_' + s[0] for s in SWITCHES if s[1] == part], None) for part in dict.fromkeys(s[1] for s in SWITCHES)],
    hints={'name': 'For example: Engineer', 'note': 'For example: looks after the vehicles'}, extra='fleetops.admin_role_extra', values=lambda r: {'needs': json.dumps(NEEDS), 'members': r.sudo().user_ids},
    delete=lambda r: True, intro='Make your own roles and switch on what each one can see and do. Give a role to somebody under Team, or in an invitation. Only owners can change roles.',
    empty='No own roles yet. Owner, manager, marketing and driver are always there.')

# ---------------- one message to many ----------------
def write_first(rec, vals):
    """A new announcement without a text is written by the AI, when the company has a key."""
    if rec.id or vals.get('body'):
        return None
    Writer = rec.env['fleetops.writer']
    if not Writer._ready(rec.env.company):
        raise UserError("Write the message yourself. If AI should do it, an owner first adds an OpenAI key under Settings, AI writing.")
    vals.update({k: v for k, v in Writer._draft(rec.env.company, vals.get('about'), vals.get('tone') or 'friendly', vals.get('language'), vals.get('audience')).items() if not vals.get(k)})
    return 'AI wrote a draft. Read it before you send it.'


def news_cards(records):
    return [{'rec': r, 'pic': {'src': '/fleetops/static/src/img/news.svg'}, 'title': r.display_name, 'sub': show(r, 'audience'), 'side': show(r, 'sent_at') or show(r, 'send_at'),
             'small': '%d %s' % (r.sent_count, 'person' if r.sent_count == 1 else 'people') if r.state == 'sent' else '', 'badge': badge(r, 'state', NEWS_STATE)} for r in records]


NEWS_STATE = {'draft': GREY, 'planned': BLUE, 'sent': GREEN}
open_news = lambda r: r.state != 'sent'   # noqa: E731
can_write = lambda r: r.state == 'draft' and r.env['fleetops.writer']._ready(r.company_id)   # noqa: E731
news = Section(
    'news', 'Announcements', 'fleetops.news', ['name', 'audience', 'state', 'send_at', 'sent_at', 'sent_count'], icon='fa-bullhorn', menu='Messages', also=('marketing',), cards=news_cards, domain=own,
    intro='One message to many people: a festival greeting, or a change that everybody must know.', order='id desc', search=['name', 'about', 'body'],
    board=Board('state', [('draft', 'Drafts', GREY, None), ('planned', 'Planned', BLUE, None), ('sent', 'Sent', GREEN, None)], last=('sent',)),
    tabs=[('all', 'All', []), ('open', 'Drafts and planned', [('state', '!=', 'sent')]), ('sent', 'Sent', [('state', '=', 'sent')])],
    form=[('What do you want to say?', ['about', 'tone', 'language'], open_news), ('The message', ['name', 'body'], None),
          ('Who gets it, and how', ['audience', 'by_chat', 'by_mail'], None), ('Send it later', ['send_at', 'every_year'], lambda r: r.state != 'sent' or r.send_at)],
    hints={'about': 'A few words are enough for the AI. For example: Happy Dashain, or: more loads this month because we are behind our goal.',
           'body': 'Leave it empty and AI writes it. {name} becomes the first name of the reader.', 'send_at': 'Leave this empty to send it yourself.', 'every_year': 'Good for festivals and birthdays of the company.'},
    hidden_options={'audience': lambda r: () if r.env.user._fleetops_can('news') else ('everyone', 'drivers', 'managers', 'marketing')},
    before_save=write_first, locked=lambda r: r.state != 'draft' and bool(r.id), badges={'state': NEWS_STATE}, history=True, delete=open_news, extra='fleetops.admin_news_extra',
    values=lambda r: {'reach': r._reach() if r.id and r.state != 'sent' else (0, 0), 'ai_ready': r.env['fleetops.writer']._ready(r.env.company)}, export=False, empty='No announcements yet.',
    actions=[
        Act('send', 'Send now', lambda r, a: r.action_send(), when=lambda r: r.state != 'sent' and r.body and r.name, style='primary', confirm='Send this now? It cannot be taken back.'),
        Act('plan', 'Plan it', lambda r, a: r.action_plan(), when=lambda r: r.state == 'draft' and r.send_at and r.body),
        Act('unplan', 'Do not send it on its own', lambda r, a: r.action_unplan(), when=lambda r: r.state == 'planned'),
        Act('write', 'Write it again with AI', lambda r, a: r.action_write(), when=lambda r: can_write(r) and r.about, confirm='AI writes a new text. The text you have now is replaced.'),
        Act('shorter', 'AI: make it shorter', lambda r, a: r.action_change('shorter'), when=lambda r: can_write(r) and r.body),
        Act('warmer', 'AI: make it warmer', lambda r, a: r.action_change('warmer'), when=lambda r: can_write(r) and r.body),
        Act('clearer', 'AI: make it clearer', lambda r, a: r.action_change('clearer'), when=lambda r: can_write(r) and r.body)])

# ---------------- what the company plans to do ----------------
def move_task(state):
    def run(rec, answers):
        rec.state = state
        return 'Moved to %s.' % show(rec, 'state')
    return run


def task_cards(records):
    today = fields.Date.context_today(records)
    rows = []
    for r in records:
        late = r.date_due and r.date_due < today and r.state != 'done'
        mark = {'text': 'Late', 'style': RED} if late else {'text': 'Important', 'style': AMBER} if r.important and r.state != 'done' else None
        rows.append({'rec': r, 'pic': picture(r.user_id or r.create_uid), 'title': r.name, 'sub': r.user_id.sudo().name or 'Nobody yet', 'mark': mark,
                     'side': 'Until %s' % show(r, 'date_due') if r.date_due else '', 'small': show(r, 'area'), 'badge': badge(r, 'state', TASK_STATE)})
    return rows


TASK_STATE = {'todo': GREY, 'doing': BLUE, 'waiting': AMBER, 'blocked': RED, 'done': GREEN}
TASK_STEPS = [('todo', 'To do'), ('doing', 'In progress'), ('waiting', 'On hold'), ('blocked', 'Blocked'), ('done', 'Done')]
tasks = Section(
    'tasks', 'Task board', 'fleetops.task', ['name', 'area', 'user_id', 'date_due', 'state'], one='Task', icon='fa-columns', menu='Task board', role='owner', cards=task_cards, domain=own,
    intro='What your company is working on. Owners see this board, and people with a role that may use it.', order='important desc, date_due, id desc', search=['name', 'note', 'user_id.name'],
    board=Board('state', [(key, name, TASK_STATE[key], 'to_' + key) for key, name in TASK_STEPS], last=('done',), first=True, add=True),
    tabs=[('open', 'Open', [('state', '!=', 'done')]), ('done', 'Done', [('state', '=', 'done')])],
    form=[('Task', ['name', 'note'], None), ('Plan', ['state', 'area', 'user_id', 'date_due', 'important'], None)], required=['name'],
    options={'user_id': lambda r: [('share', '=', False), ('company_ids', 'in', r.env.company.id), ('fleetops_role', 'not in', ('customer', False))]},
    labels={'name': 'What has to be done', 'note': 'Details', 'state': 'Where it is', 'area': 'About', 'user_id': 'Who does it', 'date_due': 'Until', 'important': 'Important'},
    badges={'state': TASK_STATE}, history=True, delete=lambda r: True, empty='Nothing planned yet. Add what your company wants to do next.',
    actions=[Act('to_' + key, 'Move to %s' % name, move_task(key), when=lambda r, key=key: r.state != key, style='outline-secondary') for key, name in TASK_STEPS])

# ---------------- set up ----------------
places = Section(
    'places', 'Places', 'fleetops.location', ['name', 'address', 'contact_phone', 'customer_id', 'has_position'], icon='fa-map-marker', menu='Settings',
    domain=lambda env: [('company_id', 'in', (False, env.company.id))], order='name', search=['name', 'address'],
    form=[('Place', ['name', 'address', 'contact_name', 'contact_phone'], None), ('Position', ['lat', 'lng'], None)],
    locked=lambda r: bool(r.id and not r.company_id), extra='fleetops.admin_place_extra',
    values=lambda r: {'tiles': r.env['fleetops.routing']._tiles()}, labels={'customer_id': 'Added by'},
    hints={'lat': 'Click on the map below, or type the numbers.'}, empty='No places yet.',
    actions=[Act('hide', 'Remove', lambda r, a: r.write({'active': False}) and '/fleet/admin/places', when=lambda r: r.company_id, style='outline-danger',
                 confirm='Remove this place? Old trips keep it.')])

checklist = Section(
    'checklist', 'Checklist', 'fleetops.checklist.item', ['name', 'critical', 'sequence'], one='Checklist item', icon='fa-list-ul', menu='Settings', domain=own,
    order='sequence, id', form=[('Item', ['name', 'critical', 'sequence'], None)], labels={'sequence': 'Position'}, delete=lambda r: True, export=False,
    intro='What drivers check before a trip. A problem with a critical item stops the trip until you decide.')

messages = Section(
    'sms', 'SMS log', 'fleetops.sms', ['create_date', 'phone', 'body', 'shipment_id', 'state', 'error'], icon='fa-commenting-o', menu='Settings', create=False,
    domain=own, order='id desc', search=['phone', 'body'], form=[('Message', ['phone', 'body', 'shipment_id', 'state', 'error', 'sent_at'], None)],
    locked=lambda r: True, badges={'state': {'queued': AMBER, 'sent': GREEN, 'failed': RED}}, labels={'create_date': 'Created'}, title=lambda r: 'SMS to %s' % r.phone,
    empty='No SMS yet.')

SECTIONS = {s.key: s for s in (
    news, shipments, requests, issues, vehicles, maintenance, inspections, documents, drivers, crew, team, team_invites, roles,
    customers, customer_invites, invoices, payments, costs, tasks, places, checklist, messages)}
# What opens a screen for a role that the owner made, and what its buttons need
SWITCH_OF = {
    'shipments': ('trips', 'trips_edit'), 'requests': ('trips', 'trips_edit'), 'issues': ('road', 'road'), 'vehicles': ('vehicles', 'vehicles_edit'),
    'maintenance': ('vehicles', 'vehicles_edit'), 'documents': ('vehicles', 'vehicles_edit'), 'inspections': ('vehicles', 'road'), 'drivers': ('people', 'people_edit'),
    'crew': ('people', 'people_edit'), 'customers': ('customers', 'customers_edit'), 'customer-invites': ('customers', 'customers_edit'), 'invoices': ('money', 'money_edit'),
    'payments': ('money', 'money_edit'), 'costs': ('money', 'money_edit'), 'news': ('news', 'news'), 'tasks': ('tasks', 'tasks')}
for _key, (_see, _change) in SWITCH_OF.items():
    SECTIONS[_key].needs, SECTIONS[_key].change = tuple({_see, _change}) if _key == 'inspections' else (_see,), _change


# ---------------- settings, one page each ----------------
def setting(key, label, groups, **kw):
    return Section('settings/' + key, label, 'fleetops.proof.config', ['name'], single=True, create=False, domain=own, form=groups, **kw)


SETTINGS = {s.key.split('/')[1]: s for s in (
    setting('prices', 'Prices', [
        ('General', ['currency_id', 'fuel_price', 'handling_rate', 'tax_name', 'tax_percent'], None),
        ('Late deliveries', ['overrun_cap_pct', 'overrun_grace_minutes'], None), ('Delivery types', ['city_limit_km'], None)],
        intro='Used for the price a customer sees while booking. Existing shipments keep their price.',
        rows=[Rows('rate_ids', 'Price per vehicle type', ['vehicle_type', 'daily_rate', 'hourly_rate', 'fuel_efficiency'], add='Add a vehicle type'),
              Rows('tier_ids', 'Discount for long bookings', ['min_days', 'percent'], add='Add a discount')]),
    setting('payments', 'Online payments', [('Customers', ['online_payment'], None)], extra='fleetops.admin_provider_extra',
            intro='The money goes straight to your own account with the payment provider.'),
    setting('distances', 'Distances', [('Google', ['google_distances', 'google_key', 'google_daily_limit'], None)], secret=['google_key'], role='owner',
            intro='Off: distances are measured on the free map, or estimated from it. On: road distances come from Google, with your own Google account. '
                  'Google may charge you for each request. If Google does not answer, or the daily limit is reached, the free way is used.',
            hints={'google_key': 'Make a key in the Google Cloud console, switch on the "Routes API" for it, and limit the key to that API.'},
            actions=[Act('test', 'Test the key', lambda r, a: r.action_test_google(), when=lambda r: r.google_key, role='owner')]),
    setting('proof', 'Delivery proof', [('What drivers must collect at each drop-off', [
        'require_signature', 'require_photo', 'require_name', 'require_phone', 'require_barcode'], None)]),
    setting('tracking', 'Live location', [
        ('Location', ['tracking_mode', 'route_history_days'], None), ('Arrival estimates', ['avg_speed_kmh', 'stop_minutes'], None)],
        intro='Tell your drivers that their position is shared during a trip.', extra='fleetops.admin_tracker_extra',
        actions=[Act('key', 'Make a new tracker key', lambda r, a: r.action_new_tracker_token() or 'New key made. Enter it in your trackers.',
                     when=lambda r: r.tracking_mode == 'tracker', role='owner', confirm='Make a new key? Trackers with the old key stop working.')]),
    setting('ai', 'AI writing', [('OpenAI', ['ai_key', 'ai_model'], None)], secret=['ai_key'], role='owner',
            intro='With your own OpenAI key, AI writes announcements for you. OpenAI gets what you type and the name of your company, never names or numbers of customers or staff. OpenAI charges your account.',
            hints={'ai_key': 'Make a key at platform.openai.com, under API keys.', 'ai_model': 'The usual one is gpt-4o-mini: good and cheap.'},
            actions=[Act('test', 'Test the key', lambda r, a: r.action_test_ai(), when=lambda r: r.ai_key, role='owner')]),
    setting('messages', 'Messages', [
        ('Email', ['notify_customers'], None), ('SMS', ['sms_enabled', 'sms_mode', 'sms_country_code'], None),
        ('Twilio', ['twilio_sid', 'twilio_token', 'twilio_from'], lambda r: r.sms_mode == 'twilio'),
        ('Other provider', ['sms_url', 'sms_http_method', 'sms_token'], lambda r: r.sms_mode == 'http')], secret=['twilio_token', 'sms_token']),
)}
