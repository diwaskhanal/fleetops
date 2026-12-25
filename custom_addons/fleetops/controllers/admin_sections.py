"""The screens of /fleet/admin: which fields and buttons each one has. Nothing here gives any rights."""
from odoo import fields
from odoo.exceptions import UserError

from ..models.shipment import CANCEL_REASONS
from .admin_engine import Act, Rows, Section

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
    vehicle, driver, why = rec.env['fleetops.matcher']._best(rec.company_id, rec.scheduled_start, rec.expected_delivery, rec.weight, rec.origin_id)
    rec.write({'vehicle_id': vehicle.id, 'driver_id': driver.id})
    return 'Chosen for you. ' + why


def route_values(rec):
    return {'has_map': bool(rec.id and rec._route_places())}


STOPS = Rows('stop_ids', 'Route', ['kind', 'location_id', 'weight', 'boxes', 'from_no', 'leg_km', 'note'], add='Add a stop',
             ordered=True, replace=True, start=2,
             help='At least one pickup and one drop-off, in driving order. Leave the distance empty and it is filled in from the map.')
KINDS = [('city', 'Within the city', [('delivery_type', '=', 'city')]), ('intercity', 'Between cities', [('delivery_type', '=', 'intercity')])]
STOP_LABELS = {'stop_ids.kind': 'What', 'stop_ids.location_id': 'Place', 'stop_ids.weight': 'Weight (kg)', 'stop_ids.leg_km': 'Km from last stop',
               'stop_ids.from_no': 'Cargo from stop no.'}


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
    best = vehicles[0][0] if vehicles else None
    return [ranked('vehicle', 'Vehicle', vehicles), ranked('driver', 'Driver', Matcher._drivers(rec._get_available_drivers(*args), best, rec.scheduled_start))]


def ranked(name, label, rows):
    return {'name': name, 'label': label, 'type': 'select', 'required': True, 'value': rows[0][0].id if rows else '',
            'options': [(r.id, '%s (%s)' % (r.sudo().display_name, why) if why else r.sudo().display_name) for r, why in rows],
            'hint': 'The first one fits best.' if len(rows) > 1 else ''}


REQUEST_STATUS = {'submitted': AMBER, 'approved': GREEN, 'rejected': RED, 'cancelled': GREY}
requests = Section(
    'requests', 'Requests', 'fleetops.shipment.request', ['name', 'customer_id', 'origin_id', 'destination_id', 'delivery_type', 'scheduled_start', 'estimated_cost', 'status'],
    icon='fa-inbox', filters=KINDS, menu='Work', intro='Bookings from your customers. Approve one to turn it into a shipment.',
    domain=own, order='create_date desc', search=['name', 'customer_id.name', 'origin_id.name', 'destination_id.name'],
    tabs=[('waiting', 'To approve', [('status', '=', 'submitted')]), ('approved', 'Approved', [('status', '=', 'approved')]),
          ('closed', 'Closed', [('status', 'in', ('rejected', 'cancelled'))])],
    form=[('Booking', ['customer_id', 'vehicle_type', 'scheduled_start', 'expected_delivery', 'preferred_vehicle_id', 'notes'], None)],
    rows=[STOPS], labels=dict(STOP_LABELS, estimated_cost='Price', name='Number'), badges={'status': REQUEST_STATUS},
    options={'customer_id': mine, 'preferred_vehicle_id': mine},
    locked=lambda r: bool(r.id and r.status != 'submitted'), before_save=use_stops, after_save=settle_route,
    count=lambda env: env['fleetops.shipment.request'].search_count(own(env) + [('status', '=', 'submitted')]),
    extra='fleetops.admin_request_extra', values=route_values, history=True, empty='No requests here.',
    actions=[
        Act('approve', 'Approve', approve, when=lambda r: r.status == 'submitted', style='primary', ask=ask_approve),
        Act('reject', 'Reject', lambda r, a: r.action_reject(), when=lambda r: r.status == 'submitted', style='outline-danger',
            confirm='Reject this request? The customer sees it as rejected.'),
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
            return [('id', 'in', rec['available_%s_ids' % field[:-3]].ids)]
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
    return dict(route_values(rec), payments=rec.payment_ids, costs=rec.expense_ids, proofs=done.filtered(
        lambda s: s.state != 'pending' or s.fail_reason or s.loader_ids), checks=rec.env['fleetops.inspection'].search([('shipment_id', '=', rec.id)]))


SHIPMENT_STATUS = {'draft': GREY, 'confirmed': BLUE, 'in_transit': AMBER, 'delivered': GREEN, 'cancelled': RED}
shipments = Section(
    'shipments', 'Shipments', 'fleetops.shipment', ['name', 'customer_id', 'origin_id', 'destination_id', 'boxes', 'vehicle_id', 'driver_id', 'scheduled_start', 'status'],
    icon='fa-truck', filters=KINDS, menu='Work', domain=own, order='scheduled_start desc, id desc',
    search=['name', 'customer_id.name', 'vehicle_id.name', 'driver_id.name', 'origin_id.name', 'destination_id.name'],
    tabs=[('open', 'Open', [('status', 'in', ('draft', 'confirmed', 'in_transit'))]), ('draft', 'Draft', [('status', '=', 'draft')]),
          ('confirmed', 'Confirmed', [('status', '=', 'confirmed')]), ('road', 'On the road', [('status', '=', 'in_transit')]),
          ('delivered', 'Delivered', [('status', '=', 'delivered')]), ('cancelled', 'Cancelled', [('status', '=', 'cancelled')])],
    form=[('Trip', ['customer_id', 'scheduled_start', 'expected_delivery', 'vehicle_id', 'driver_id'], None),
          ('Late charge', ['overrun_waived', 'overrun_waive_reason'], lambda r: r.id and r.status == 'delivered')],
    rows=[STOPS], labels=dict(STOP_LABELS, name='Number', scheduled_start='Start', expected_delivery='Planned delivery'), required=['customer_id', 'expected_delivery'], optional=['vehicle_id', 'driver_id'],
    options={'customer_id': mine, 'vehicle_id': free('vehicle_id'), 'driver_id': free('driver_id')},
    hints={'vehicle_id': 'Leave this and the driver empty: the best free ones are chosen for you.'},
    badges={'status': SHIPMENT_STATUS}, locked=shipment_locked, before_save=fill_in, after_save=settle_route,
    extra='fleetops.admin_shipment_extra', values=shipment_values, history=True, empty='No shipments here.',
    delete=lambda r: r.status == 'draft' or (r.status == 'cancelled' and r.can_reopen),
    actions=[
        Act('confirm', 'Confirm', lambda r, a: r.action_confirm(), when=lambda r: r.status == 'draft', style='primary'),
        Act('start', 'Start the trip', lambda r, a: r.action_in_transit(), when=lambda r: r.status == 'confirmed', style='primary',
            confirm='Start this trip? Vehicle, driver and route can no longer be changed.'),
        Act('delivered', 'Mark as delivered', lambda r, a: r.action_delivered(), when=lambda r: r.status == 'in_transit', style='primary',
            confirm='Mark this shipment as delivered? This cannot be undone.'),
        Act('pay', 'Record a payment', record_payment, when=lambda r: r.status != 'cancelled' and r.balance > 0.005, ask=ask_payment),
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
    'issues', 'Delivery problems', 'fleetops.stop', ['shipment_id', 'location_id', 'fail_reason', 'fail_suggestion', 'fail_at', 'state'],
    one='Delivery problem', icon='fa-exclamation-triangle', menu='Work', create=False,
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
    Insight = rec.env['fleetops.insight']
    return Insight._summary(Insight._trips(year_back(rec), [('driver_id', '=', rec.id)])) if rec.id else None


vehicles = Section(
    'vehicles', 'Vehicles', 'fleetops.vehicle', ['name', 'license_plate', 'vehicle_type', 'driver_id', 'max_weight_capacity', 'odometer_km', 'next_service_date', 'status'],
    icon='fa-car', menu='Fleet', domain=own, order='name', search=['name', 'license_plate', 'driver_id.name'],
    form=[('Vehicle', ['name', 'license_plate', 'vehicle_type', 'max_weight_capacity', 'driver_id', 'status'], None),
          ('Price', ['daily_rate', 'hourly_rate', 'fuel_efficiency'], None),
          ('Service plan', ['odometer_km', 'last_service_date', 'last_service_km', 'maint_interval_months', 'maint_interval_days', 'maint_interval_km',
                            'maint_km_warning', 'maint_duration_days'], None)],
    options={'driver_id': mine}, hints={'maint_interval_months': 'A service is planned on its own when either the time or the distance is reached.'},
    rows=[Rows('part_ids', 'Parts to watch', ['name', 'interval_months', 'interval_km', 'last_replaced_date', 'last_replaced_km'], add='Add a part',
               help='For example tyres or brake pads. Due parts are added to the next service.')],
    badges={'status': {'available': GREEN, 'in_transit': AMBER, 'maintenance': RED}}, extra='fleetops.admin_vehicle_extra', values=lambda r: {'fuel': (r.env['fleetops.insight']._fuel(year_back(r), r) or [None])[0] if r.id else None},
    delete=lambda r: not r.shipment_count and not r.maintenance_ids and not r.expense_ids, empty='No vehicles yet. Add your first one.')

drivers = Section(
    'drivers', 'Drivers', 'fleetops.driver', ['name', 'phone', 'license_number', 'can_drive_truck', 'can_drive_van', 'can_drive_bike', 'is_available'],
    icon='fa-id-card-o', menu='Fleet', domain=own, order='name', search=['name', 'phone', 'license_number'],
    form=[('Driver', ['name', 'phone', 'email', 'license_number'], None), ('May drive', ['can_drive_truck', 'can_drive_van', 'can_drive_bike'], None),
          ('Login', ['user_id'], lambda r: r.id)],
    locked=lambda r: {'user_id'}, labels={'is_available': 'Free now', 'user_id': 'Signs in as', 'license_number': 'Licence number'},
    hints={'user_id': 'Empty: invite this person under Team, with the same email address.'},
    extra='fleetops.admin_driver_extra', values=lambda r: {'results': driver_results(r)}, delete=lambda r: not r.shipment_count and not r.user_id, empty='No drivers yet.')

crew = Section(
    'crew', 'Loading crew', 'fleetops.loader', ['name', 'phone'], one='Crew member', icon='fa-cubes', menu='Fleet', domain=own, order='name',
    search=['name', 'phone'], form=[('Person', ['name', 'phone'], None)], extra='fleetops.admin_crew_extra', values=lambda r: {'loads': r.env['fleetops.stop'].search(
        [('loader_ids', 'in', r.ids), ('company_id', '=', r.env.company.id)], order='done_at desc', limit=20) if r.id else []},
    intro='The people who put the cargo in the vehicles. Drivers tick them at every pickup.', empty='Nobody yet. Add the people who load your vehicles.',
    actions=[Act('hide', 'Remove', lambda r, a: r.write({'active': False}) and '/fleet/admin/crew', style='outline-danger',
                 confirm='Remove this person from the list? Old trips keep the name.')])

maintenance = Section(
    'maintenance', 'Maintenance', 'fleetops.maintenance', ['name', 'vehicle_id', 'maintenance_type', 'start_date', 'end_date', 'cost', 'status'],
    one='Maintenance job', icon='fa-wrench', menu='Fleet', domain=own, order='start_date desc, id desc', search=['name', 'vehicle_id.name', 'description'],
    tabs=[('open', 'Open', [('status', 'in', ('planned', 'in_progress'))]), ('done', 'Done', [('status', '=', 'done')]), ('all', 'All', [])],
    form=[('Job', ['name', 'vehicle_id', 'maintenance_type', 'description', 'start_date', 'end_date', 'cost', 'currency_id'], None),
          ('Parts to replace', ['part_ids'], lambda r: r.id and r.vehicle_id.part_ids)],
    options={'vehicle_id': mine, 'part_ids': lambda r: [('vehicle_id', '=', r.vehicle_id.id)]},
    locked=lambda r: bool(r.id and r.status in ('done', 'cancelled')), history=True,
    badges={'status': {'planned': BLUE, 'in_progress': AMBER, 'done': GREEN, 'cancelled': GREY}}, empty='No maintenance jobs here.',
    actions=[Act('start', 'Start the work', lambda r, a: r.action_start(), when=lambda r: r.status == 'planned', style='primary'),
             Act('done', 'Finished', lambda r, a: r.action_done(), when=lambda r: r.status == 'in_progress', style='primary'),
             Act('cancel', 'Cancel job', lambda r, a: r.action_cancel(), when=lambda r: r.status in ('planned', 'in_progress'), style='outline-danger',
                 confirm='Cancel this maintenance job?')])


def override(rec, answers):
    rec.override_reason = answers['reason']
    rec.action_override()
    return 'The trip may start.'


blocked = lambda r: r.result == 'blocked' and r.decision == 'pending'   # noqa: E731
inspections = Section(
    'inspections', 'Vehicle checks', 'fleetops.inspection', ['vehicle_id', 'driver_id', 'shipment_id', 'date', 'odometer_km', 'result', 'decision'],
    icon='fa-check-square-o', menu='Fleet', create=False, domain=own, order='id desc', search=['vehicle_id.name', 'driver_id.name', 'shipment_id.name'],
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
    'documents', 'Documents', 'fleetops.document', ['name', 'number', 'expiry_date', 'days_left', 'status'], icon='fa-file-text-o', menu='Fleet',
    domain=own, order='expiry_date, id', search=['name', 'number'], intro='Insurance, permits and licences. You are reminded before they run out.',
    form=[('Document', ['doc_type', 'vehicle_id', 'driver_id', 'number', 'issue_date', 'expiry_date', 'file', 'note'], None)],
    options={'vehicle_id': mine, 'driver_id': mine}, hints={'vehicle_id': 'Choose a vehicle or a driver, not both.'},
    badges={'status': {'valid': GREEN, 'soon': AMBER, 'expired': RED}}, delete=lambda r: True, empty='No documents yet.')


# ---------------- money ----------------
invoices = Section(
    'invoices', 'Invoices', 'fleetops.shipment', ['name', 'customer_id', 'pod_delivered_at', 'final_cost', 'amount_paid', 'balance', 'payment_state'],
    icon='fa-file-o', menu='Money', create=False, opens='shipments', domain=lambda env: own(env) + [('status', '=', 'delivered')], order='pod_delivered_at desc',
    search=['name', 'customer_id.name'], intro='Every delivered shipment has an invoice. Open one to print it or to record a payment.',
    tabs=[('unpaid', 'To be paid', [('payment_state', '!=', 'paid')]), ('paid', 'Paid', [('payment_state', '=', 'paid')]), ('all', 'All', [])],
    labels={'name': 'Shipment', 'pod_delivered_at': 'Delivered', 'final_cost': 'Total', 'amount_paid': 'Paid', 'payment_state': 'Payment'},
    badges={'payment_state': {'unpaid': RED, 'partial': AMBER, 'paid': GREEN}}, empty='Nothing here.')


def void_payment(rec, answers):
    rec._void(answers['reason'])
    return 'The payment is cancelled.'


payments = Section(
    'payments', 'Payments', 'fleetops.payment', ['date', 'shipment_id', 'amount', 'method', 'reference', 'state'], icon='fa-money', menu='Money',
    create=False, domain=own, order='date desc, id desc', search=['shipment_id.name', 'reference'],
    form=[('Payment', ['shipment_id', 'amount', 'method', 'date', 'reference', 'note', 'recorded_by'], None),
          ('Cancelled', ['void_reason', 'voided_by'], lambda r: r.state == 'void')],
    locked=lambda r: True, badges={'state': {'recorded': GREEN, 'void': RED}}, title=lambda r: 'Payment for %s' % r.shipment_id.name,
    empty='No payments yet.', actions=[
        Act('void', 'Cancel this payment', void_payment, when=lambda r: r.state != 'void' and not r.transaction_id, role='owner', style='outline-danger',
            ask=lambda r: [text('reason', 'Reason', True)])])

costs = Section(
    'costs', 'Fuel and costs', 'fleetops.expense', ['date', 'name', 'driver_id', 'shipment_id', 'amount', 'fuel_check', 'state'], one='Cost', icon='fa-tint', menu='Money', domain=own,
    order='date desc, id desc', search=['vehicle_id.name', 'driver_id.name', 'shipment_id.name', 'note'],
    tabs=[('check', 'To check', [('state', '=', 'submitted')]), ('approved', 'Approved', [('state', '=', 'approved')]), ('rejected', 'Rejected', [('state', '=', 'rejected')])],
    filters=[(k, label, [('category', '=', k)]) for k, label in (('fuel', 'Fuel'), ('toll', 'Toll'), ('parking', 'Parking'), ('repair', 'Repairs'), ('fine', 'Fines'), ('food', 'Driver allowance'), ('other', 'Other'))],
    form=[('Cost', ['vehicle_id', 'driver_id', 'shipment_id', 'category', 'date', 'amount', 'currency_id', 'litres', 'odometer_km', 'receipt', 'note'], None),
          ('Fuel check', ['fuel_check'], lambda r: r.id and r.category == 'fuel')],
    hints={'litres': 'For fuel. With the odometer you see how far the vehicle went per litre.'},
    options={'vehicle_id': mine, 'driver_id': mine, 'shipment_id': lambda r: mine(r) + [('status', 'in', ('in_transit', 'delivered'))]},
    locked=lambda r: bool(r.id and r.state != 'submitted') or {'fuel_check'}, badges={'state': {'submitted': AMBER, 'approved': GREEN, 'rejected': RED}},
    count=lambda env: env['fleetops.expense'].search_count(own(env) + [('state', '=', 'submitted')]),
    delete=lambda r: r.state != 'approved', empty='No costs here. Drivers can send fuel and other costs from their phone.',
    actions=[Act('approve', 'Approve', lambda r, a: r.action_approve(), when=lambda r: r.state != 'approved', style='primary'),
             Act('reject', 'Reject', lambda r, a: r.action_reject(), when=lambda r: r.state != 'rejected', style='outline-danger')])


# ---------------- people ----------------
customers = Section(
    'customers', 'Customers', 'fleetops.customer', ['name', 'phone', 'email', 'shipment_count', 'user_id'], icon='fa-users', menu='People', also=('marketing',), domain=own,
    order='name', search=['name', 'phone', 'email'], form=[('Customer', ['name', 'phone', 'email', 'address', 'user_id'], None)],
    locked=lambda r: {'user_id'}, labels={'user_id': 'Signs in as', 'shipment_count': 'Shipments'}, history=True, extra='fleetops.admin_customer_extra',
    delete=lambda r: not r.shipment_count and not r.user_id, empty='No customers yet.',
    actions=[Act('invite', 'Make an invitation link', lambda r, a: r.action_send_invitation(), when=lambda r: not r.user_id, style='primary'),
             Act('erase', 'Erase personal data', lambda r, a: r.action_erase_personal_data() and 'The personal data is erased.', role='owner', style='outline-danger',
                 confirm="Erase this customer's personal data for good? Shipments and amounts stay. This cannot be undone.")])

INVITE_BADGE = {'state': {'pending': AMBER, 'used': GREEN}}
customer_invites = Section(
    'customer-invites', 'Customer invitations', 'fleetops.customer.invite', ['name', 'email', 'expires_at', 'state'], one='Invitation', icon='fa-envelope-o',
    menu='People', also=('marketing',), domain=own, order='create_date desc', search=['name', 'email'], form=[('Invitation', ['name', 'email', 'expires_at'], None)],
    locked=lambda r: bool(r.id), extra='fleetops.admin_link_extra', title=lambda r: 'Invitation for %s' % (r.name or r.email or 'a customer'),
    delete=lambda r: r.state == 'pending', badges=INVITE_BADGE, export=False, empty='No invitations yet.',
    intro='A customer opens the link, chooses a password and can then book online.')

team = Section(
    'team', 'Team', 'res.users', ['name', 'login', 'fleetops_role', 'active'], one='Team member', icon='fa-user-circle-o', menu='People', role='owner', create=False,
    domain=lambda env: [('share', '=', False), ('company_ids', 'in', env.company.id), ('fleetops_role', 'in', ('owner', 'manager', 'marketing', 'driver')),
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

# ---------------- set up ----------------
places = Section(
    'places', 'Places', 'fleetops.location', ['name', 'address', 'contact_phone', 'customer_id', 'has_position'], icon='fa-map-marker', menu='Set up',
    domain=lambda env: [('company_id', 'in', (False, env.company.id))], order='name', search=['name', 'address'],
    form=[('Place', ['name', 'address', 'contact_name', 'contact_phone'], None), ('Position', ['lat', 'lng'], None)],
    locked=lambda r: bool(r.id and not r.company_id), extra='fleetops.admin_place_extra',
    values=lambda r: {'tiles': r.env['fleetops.routing']._tiles()}, labels={'customer_id': 'Added by'},
    hints={'lat': 'Click on the map below, or type the numbers.'}, empty='No places yet.',
    actions=[Act('hide', 'Remove', lambda r, a: r.write({'active': False}) and '/fleet/admin/places', when=lambda r: r.company_id, style='outline-danger',
                 confirm='Remove this place? Old trips keep it.')])

checklist = Section(
    'checklist', 'Checklist', 'fleetops.checklist.item', ['name', 'critical', 'sequence'], one='Checklist item', icon='fa-list-ul', menu='Set up', domain=own,
    order='sequence, id', form=[('Item', ['name', 'critical', 'sequence'], None)], labels={'sequence': 'Position'}, delete=lambda r: True, export=False,
    intro='What drivers check before a trip. A problem with a critical item stops the trip until you decide.')

messages = Section(
    'sms', 'SMS log', 'fleetops.sms', ['create_date', 'phone', 'body', 'shipment_id', 'state', 'error'], icon='fa-commenting-o', menu='Set up', create=False,
    domain=own, order='id desc', search=['phone', 'body'], form=[('Message', ['phone', 'body', 'shipment_id', 'state', 'error', 'sent_at'], None)],
    locked=lambda r: True, badges={'state': {'queued': AMBER, 'sent': GREEN, 'failed': RED}}, labels={'create_date': 'Created'}, title=lambda r: 'SMS to %s' % r.phone,
    empty='No SMS yet.')

SECTIONS = {s.key: s for s in (
    requests, shipments, issues, vehicles, drivers, crew, maintenance, inspections, documents, invoices, payments, costs,
    customers, customer_invites, team, team_invites, places, checklist, messages)}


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
    setting('messages', 'Messages', [
        ('Email', ['notify_customers'], None), ('SMS', ['sms_enabled', 'sms_mode', 'sms_country_code'], None),
        ('Twilio', ['twilio_sid', 'twilio_token', 'twilio_from'], lambda r: r.sms_mode == 'twilio'),
        ('Other provider', ['sms_url', 'sms_http_method', 'sms_token'], lambda r: r.sms_mode == 'http')], secret=['twilio_token', 'sms_token']),
)}
