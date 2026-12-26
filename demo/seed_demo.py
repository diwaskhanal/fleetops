"""Fills an EMPTY demo database with made-up companies, people and trips. Never run it on real data.

    docker compose -p fleetops-demo -f docker-compose.demo.yml up -d
    (see the README for the whole command)
"""
from datetime import timedelta

from odoo import fields

PASSWORD = 'fleet-demo-2026'   # demo accounts only
if env['fleetops.shipment'].search_count([]):
    raise SystemExit('This database already has shipments. Nothing was changed.')


def user(company, name, login, *groups):
    return env['res.users'].with_context(no_reset_password=True).create({
        'name': name, 'login': login, 'email': login, 'password': PASSWORD, 'tz': 'Asia/Kathmandu',
        'company_id': company.id, 'company_ids': [(6, 0, company.ids)], 'group_ids': [(6, 0, [env.ref(g).id for g in groups])]})


STAFF = 'base.group_user'
npr = env.ref('base.NPR')
npr.active = True
now = fields.Datetime.now().replace(minute=0, second=0, microsecond=0)
main = env.ref('base.main_company')
main.name = 'FleetOps Platform'
user(main, 'Platform Admin', 'platform@demo.test', STAFF, 'fleetops.group_fleetops_platform')
provider = env['payment.provider'].search([('code', '=', 'demo'), ('company_id', '=', main.id)], limit=1)
if provider:
    provider.write({'state': 'test', 'is_published': True})
    provider.payment_method_ids.active = True

for number, name in enumerate(('Himal Cargo', 'Terai Movers')):
    company = env['res.company'].create({'name': name, 'currency_id': npr.id})
    short = name.split()[0].lower()
    owner = user(company, name.split()[0] + ' Owner', 'owner@%s.test' % short, STAFF, 'fleetops.group_fleetops_owner')
    manager = user(company, name.split()[0] + ' Manager', 'manager@%s.test' % short, STAFF, 'fleetops.group_fleetops_manager')
    user(company, name.split()[0] + ' Marketing', 'marketing@%s.test' % short, STAFF, 'fleetops.group_fleetops_marketing')
    env['fleetops.subscription']._start_trial(company, env.ref('fleetops.plan_business'))
    env['fleetops.proof.config']._for_company(company).write({'tax_percent': 13, 'online_payment': 'confirmed', 'tracking_mode': 'phone'})
    if provider:
        env['fleetops.payment.setup'].with_user(owner).create({'code': 'demo', 'mode': 'test', 'when': 'confirmed'}).action_save()
    vehicles = env['fleetops.vehicle'].create([
        {'name': label, 'license_plate': 'BA %d KHA %d' % (number + 1, 1000 + i), 'vehicle_type': kind, 'max_weight_capacity': cap,
         'fuel_efficiency': eff, 'daily_rate': day, 'hourly_rate': hour, 'company_id': company.id}
        for i, (label, kind, cap, eff, day, hour) in enumerate((
            ('Tata Ultra', 'truck', 6000, 6, 10000, 1000), ('Eicher Pro', 'truck', 4000, 7, 9000, 900),
            ('Force Traveller', 'van', 1200, 11, 5000, 500), ('Hero Cargo', 'bike', 40, 45, 1500, 150)))])
    people = [user(company, n, '%s@%s.test' % (l, short), STAFF, 'fleetops.group_fleetops_driver') for n, l in (('Ram Driver', 'driver'), ('Sita Driver', 'driver2'))]
    drivers = env['fleetops.driver'].create([
        {'name': p.name, 'license_number': 'DL-%d-%d' % (number, i), 'user_id': p.id, 'company_id': company.id} for i, p in enumerate(people)])
    portal = user(company, 'Asha Traders', 'customer@%s.test' % short, 'base.group_portal')
    customer = env['fleetops.customer'].create({
        'name': 'Asha Traders', 'email': portal.login, 'phone': '9800000000', 'user_id': portal.id, 'company_id': company.id})
    place = {k: env.ref('fleetops.loc_' + k) for k in ('kathmandu', 'pokhara', 'chitwan', 'butwal', 'birgunj')}

    def trip(start, days, vehicle, driver, route, weight):
        stops = [(0, 0, {'sequence': 10, 'kind': 'pickup', 'location_id': place[route[0]].id, 'weight': weight})]
        share = weight / (len(route) - 1)
        stops += [(0, 0, {'sequence': 20 + 10 * i, 'kind': 'dropoff', 'location_id': place[r].id, 'weight': share, 'from_no': 1}) for i, r in enumerate(route[1:])]
        ship = env['fleetops.shipment'].create({
            'company_id': company.id, 'customer_id': customer.id, 'vehicle_id': vehicle.id, 'driver_id': driver.id,
            'origin_id': place[route[0]].id, 'destination_id': place[route[-1]].id, 'weight': weight, 'distance_km': 1,
            'scheduled_start': now + timedelta(days=start), 'expected_delivery': now + timedelta(days=start + days), 'stop_ids': stops})
        ship.action_calculate_distances()
        return ship

    trip(1, 2, vehicles[0], drivers[0], ('kathmandu', 'butwal', 'chitwan', 'pokhara'), 3000).action_confirm()
    trip(4, 1, vehicles[1], drivers[1], ('birgunj', 'kathmandu'), 2500)
    moving = trip(0.1, 1, vehicles[2], drivers[1], ('kathmandu', 'chitwan', 'pokhara'), 800)
    moving.action_confirm()
    env.flush_all()
    env.cr.execute("UPDATE fleetops_shipment SET status = 'in_transit' WHERE id = %s", [moving.id])
    env.invalidate_all()
    env['fleetops.vehicle.position'].create({'vehicle_id': vehicles[2].id, 'shipment_id': moving.id, 'lat': 27.7135, 'lng': 85.3105})
    vehicles[2].write({'last_lat': 27.7135, 'last_lng': 85.3105, 'last_ping_at': fields.Datetime.now()})
    # finished trips of the last months: planned far ahead, then moved back in time
    routes = (('kathmandu', 'pokhara'), ('birgunj', 'kathmandu'), ('kathmandu', 'butwal'), ('chitwan', 'kathmandu'), ('kathmandu', 'chitwan', 'pokhara'))
    backs = [6, 20] + [d for d in range(24, 175) if (d * 7) % 11 < 5 - d // 60]
    for i, back in enumerate(backs):
        done = trip(400 + 2 * i, 1, vehicles[i % 2], drivers[i % 2], routes[i % 5], (1500, 2600, 900, 3400, 2000)[i % 5])
        shift = 400 + 2 * i + back
        env.flush_all()
        env.cr.execute("""UPDATE fleetops_shipment SET status = 'delivered', scheduled_start = scheduled_start - %s * interval '1 day',
            expected_delivery = expected_delivery - %s * interval '1 day', pod_delivered_at = expected_delivery - %s * interval '1 day' WHERE id = %s""",
                       [shift, shift, shift, done.id])
        env.invalidate_all()
        if back > 6:
            env['fleetops.payment'].create({'shipment_id': done.id, 'amount': done.balance, 'method': 'cash'})
        if i % 4 == 0:
            done._rate((5, 4, 5, 3)[i // 4 % 4], ('On time and friendly.', '', 'Everything arrived in one piece.', 'A bit late, but fine.')[i // 4 % 4])
        env['fleetops.expense'].create({'company_id': company.id, 'vehicle_id': done.vehicle_id.id, 'shipment_id': done.id, 'driver_id': done.driver_id.id,
                                        'category': 'fuel', 'amount': 2800 + 350 * (i % 5), 'state': 'approved' if back > 6 else 'submitted'})
    today = fields.Date.context_today(company)
    env['fleetops.document'].create([
        {'company_id': company.id, 'vehicle_id': vehicles[0].id, 'doc_type': 'insurance', 'expiry_date': today + timedelta(days=12)},
        {'company_id': company.id, 'vehicle_id': vehicles[1].id, 'doc_type': 'insurance', 'expiry_date': today + timedelta(days=200)}])
    for days, goal, kind, weight, km in ((9, 'chitwan', 'van', 300, 146), (12, 'pokhara', 'truck', 2200, 200), (15, 'butwal', 'truck', 3500, 263)):
        env['fleetops.shipment.request'].create({
            'customer_id': customer.id, 'company_id': company.id, 'vehicle_type': kind, 'weight': weight, 'distance_km': km,
            'origin_id': place['kathmandu'].id, 'destination_id': place[goal].id,
            'scheduled_start': now + timedelta(days=days), 'expected_delivery': now + timedelta(days=days + 1)})
env.cr.commit()
print('Demo data is ready.')
exec(compile(open('/mnt/demo/details.py').read(), 'details.py', 'exec'))
