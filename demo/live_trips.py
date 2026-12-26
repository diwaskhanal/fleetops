"""Keeps the demo alive: made-up trucks that drive on real roads, stop, deliver and start again.

Runs next to the demo (see docker-compose.demo.yml) and does what drivers do with their phones.
It works only in the demo database. Time runs faster than in real life, so you see something move.
"""
import json
import random
import time

from odoo import fields

TICK = 5            # seconds between two positions, about what a phone does
FASTER = {'city': 4, 'intercity': 12}
SPEED = {'city': 28, 'intercity': 55}   # km/h
roads = json.load(open('/mnt/demo/roads.json'))
if env.cr.dbname != 'demo':
    raise SystemExit('This is only for the demo database.')
while 'fleetops.shipment' not in env or not env['res.company'].search_count([('name', '=', 'Himal Cargo')]):
    env.cr.rollback()
    time.sleep(15)
    if 'fleetops.shipment' not in env:
        raise SystemExit('The demo is not set up yet.')   # Docker starts this again

# company: (vehicle, plate, kind, max kg, km per litre, per day, driver, the places it goes to, one after the other)
FLEET = {'Himal Cargo': [
    ('Ashok Leyland 1616', 'BA 3 KHA 4410', 'truck', 9000, 5, 12000, 'Bikash Tamang', ('Kathmandu', 'Bharatpur, Chitwan', 'Butwal')),
    ('Tata LPT 1109', 'BA 2 KHA 7731', 'truck', 7000, 6, 11000, 'Prakash Gurung', ('Kathmandu', 'Pokhara')),
    ('Eicher Pro 3015', 'NA 4 KHA 2208', 'truck', 8000, 6, 11500, 'Suman Chaudhary', ('Birgunj', 'Kathmandu')),
    ('Mahindra Bolero', 'BA 14 CHA 3392', 'van', 1500, 12, 4500, 'Kabita Shrestha', ('Thamel, Kathmandu', 'Kalanki, Kathmandu', 'Patan, Lalitpur', 'Koteshwor, Kathmandu')),
    ('Suzuki Carry', 'BA 15 CHA 8140', 'van', 700, 15, 3500, 'Nabin Maharjan', ('Bhaktapur', 'Koteshwor, Kathmandu', 'Boudha, Kathmandu', 'Thamel, Kathmandu')),
    ('Honda Shine', 'BA 92 PA 1175', 'bike', 40, 50, 1500, 'Anita Rai', ('Balaju, Kathmandu', 'Thamel, Kathmandu', 'Boudha, Kathmandu')),
], 'Terai Movers': [
    ('Tata Signa', 'KO 1 KHA 5520', 'truck', 12000, 4, 14000, 'Ramesh Yadav', ('Biratnagar', 'Birgunj', 'Bharatpur, Chitwan')),
    ('Eicher Pro 2049', 'KO 2 KHA 9034', 'truck', 4500, 8, 9000, 'Dipak Limbu', ('Biratnagar', 'Dharan')),
    ('Ashok Leyland Dost', 'LU 3 KHA 6127', 'truck', 2500, 11, 6500, 'Sunita Tharu', ('Nepalgunj', 'Butwal', 'Pokhara')),
]}
SHOPS = ('Everest Home Store', 'Lumbini Foods', 'Gandaki Books', 'Sagarmatha Electronics', 'Koshi Textiles')
PEOPLE = ('Rita Karki', 'Mohan Thapa', 'Sarita Bista', 'Keshav Joshi', 'Nirmala KC', 'Arjun Lama')
GOODS = {'truck': (40, 160, 18), 'van': (8, 40, 12), 'bike': (1, 4, 6)}   # boxes from, to, kg per box


def road(a, b):
    leg = roads['legs'].get('%s > %s' % (a, b))
    if leg:
        return leg['km'], leg['line']
    leg = roads['legs'].get('%s > %s' % (b, a))
    return (leg['km'], leg['line'][::-1]) if leg else (None, None)


def whole_road(names):
    """[km of every leg], the line, and where on the line each stop is. None when a road is not in our file."""
    kms, line, marks = [], [], [0]
    for a, b in zip(names, names[1:]):
        km, part = road(a, b)
        if not part:
            return None
        kms.append(km)
        line += part if not line else part[1:]
        marks.append(len(line) - 1)
    return kms, line, marks


def length(a, b):
    return env['fleetops.routing']._route([a, b])['legs'][0] / 1.3   # straight line


def place(name):
    lat, lng = roads['places'][name]
    Place = env['fleetops.location']
    return Place.search([('name', '=', name), ('company_id', '=', False), ('customer_id', '=', False)], limit=1) or Place.create(
        {'name': name, 'lat': lat, 'lng': lng, 'company_id': False})


class Truck:
    def __init__(self, company, row):
        name, plate, kind, load, per_litre, day, driver, self.names = row
        self.company, self.kind, self.load = company, kind, load
        self.vehicle = env['fleetops.vehicle'].search([('license_plate', '=', plate), ('company_id', '=', company.id)]) or env['fleetops.vehicle'].create({
            'name': name, 'license_plate': plate, 'vehicle_type': kind, 'max_weight_capacity': load, 'fuel_efficiency': per_litre,
            'daily_rate': day, 'hourly_rate': day / 10, 'odometer_km': random.randint(20000, 90000), 'company_id': company.id})
        self.driver = env['fleetops.driver'].search([('name', '=', driver), ('company_id', '=', company.id)], limit=1) or env['fleetops.driver'].create({
            'name': driver, 'license_number': 'DL-' + plate[-4:], 'company_id': company.id})
        if not self.vehicle.driver_id:
            self.vehicle.driver_id = self.driver
        self.wait_until = time.time() + random.randint(0, 20)
        self.trip, self.trips = None, 0
        running = env['fleetops.shipment'].search([('vehicle_id', '=', self.vehicle.id), ('status', '=', 'in_transit')], limit=1)
        if running:
            self.follow(running)

    def follow(self, trip, start=None):
        """Load the road of this trip and find where the truck is on it."""
        self.trip = trip
        self.stops = trip._ordered_stops()
        self.names_now = self.stops.location_id and [s.location_id.name for s in self.stops]
        self.kms, self.line, self.marks = whole_road(self.names_now)
        self.speed = SPEED[trip.delivery_type or 'city'] * FASTER[trip.delivery_type or 'city'] / 3600   # km per second
        lat, lng = self.vehicle.last_lat, self.vehicle.last_lng
        self.at = 0 if start else min(range(len(self.line)), key=lambda i: (self.line[i][0] - lat) ** 2 + (self.line[i][1] - lng) ** 2)
        todo = [mark for mark, stop in zip(self.marks, self.stops) if mark and stop.state != 'done']
        if todo:
            self.at = min(self.at, todo[0] - 1)     # after a restart it still has to arrive at the next stop
        self.part, self.last = 0.0, time.time()

    def new_trip(self):
        customer = random.choice(env['fleetops.customer'].search([('company_id', '=', self.company.id), ('name', 'in', SHOPS)]))
        low, high, kg = GOODS[self.kind]
        drops = self.names[1:]
        boxes = [random.randint(low, high) // len(drops) or 1 for _ in drops]
        boxes = [min(b, int(self.load / len(drops) / kg)) for b in boxes]
        now = fields.Datetime.now()
        kms, line, marks = whole_road(self.names)
        hours = sum(kms) / 30 + len(drops)
        stops = [(0, 0, {'sequence': 10, 'kind': 'pickup', 'location_id': place(self.names[0]).id, 'boxes': sum(boxes), 'weight': sum(boxes) * kg})]
        stops += [(0, 0, {'sequence': 20 + 10 * i, 'kind': 'dropoff', 'location_id': place(n).id, 'boxes': b, 'weight': b * kg, 'from_no': 1, 'leg_km': kms[i]})
                  for i, (n, b) in enumerate(zip(drops, boxes))]
        trip = env['fleetops.shipment'].create({
            'company_id': self.company.id, 'customer_id': customer.id, 'vehicle_id': self.vehicle.id, 'driver_id': self.driver.id,
            'origin_id': place(self.names[0]).id, 'destination_id': place(self.names[-1]).id, 'weight': sum(boxes) * kg, 'distance_km': sum(kms),
            'scheduled_start': now, 'expected_delivery': fields.Datetime.add(now, hours=hours), 'stop_ids': stops})
        trip.write({'route_line': line, 'route_source': 'road'})
        trip.action_confirm()
        trip.write({'status': 'in_transit'})
        first = trip._ordered_stops()[0]
        own = [('company_id', '=', self.company.id)]
        crew = env['fleetops.loader'].search(own + [('place_id', '=', first.location_id.id)]) or env['fleetops.loader'].search(own)
        crew = crew.browse(random.sample(crew.ids, min(2, len(crew))))
        first.write({'state': 'done', 'arrived_at': now, 'done_at': now, 'boxes_counted': first.boxes, 'loader_ids': [(6, 0, crew.ids)]})
        self.follow(trip, start=True)

    def arrive(self, stop):
        now = fields.Datetime.now()
        stop.write({'state': 'done', 'arrived_at': now, 'done_at': now, 'boxes_counted': stop.boxes, 'recipient_name': random.choice(PEOPLE)})
        stop._after_change()

    def finish(self):
        self.trips += 1
        km, trip, vehicle = sum(self.kms), self.trip, self.vehicle
        vehicle.odometer_km += km
        if self.trips % 2 == 1:
            litres = round(km / vehicle.fuel_efficiency * random.uniform(0.95, 1.15), 1)
            env['fleetops.expense'].create({'company_id': self.company.id, 'vehicle_id': vehicle.id, 'shipment_id': trip.id, 'driver_id': self.driver.id,
                                            'category': 'fuel', 'amount': round(litres * 165), 'litres': litres, 'odometer_km': vehicle.odometer_km, 'state': 'approved'})
        if random.random() < 0.7:
            trip._rate(random.choice((5, 5, 5, 4, 4, 3)), '')
        if random.random() < 0.6 and trip.balance > 0:
            env['fleetops.payment'].create({'shipment_id': trip.id, 'amount': trip.balance, 'method': 'cash'})
        self.names = tuple(self.names[::-1])     # the next trip goes back
        self.trip = None
        self.wait_until = time.time() + random.randint(30, 90) + 5 * self.trips   # trips become rarer when the demo stays on for days

    def tick(self):
        now = time.time()
        if not self.trip:
            if now > self.wait_until:
                self.new_trip()
            else:
                self.vehicle._record_ping(self.vehicle.last_lat, self.vehicle.last_lng) if self.vehicle.last_ping_at else None
            return
        self.trip.invalidate_recordset(['status'])
        if self.trip.status != 'in_transit':     # somebody finished or cancelled it in the demo
            self.trip = None
            return
        if now < self.wait_until:                # unloading
            self.last = now
            self.vehicle._record_ping(*self.line[self.at])
            return
        go = self.part + min(now - self.last, 30) * self.speed * random.uniform(0.7, 1.15)
        self.last = now
        arrived = None
        while self.at < len(self.line) - 1:
            step = length(self.line[self.at], self.line[self.at + 1])
            if go < step:
                break
            go -= step
            self.at += 1
            if self.at in self.marks[1:]:
                arrived = self.stops[self.marks.index(self.at)]
                go = 0
                break
        self.part = go
        a, b = self.line[self.at], self.line[min(self.at + 1, len(self.line) - 1)]
        share = min(go / (length(a, b) or 1), 1) if a != b else 0
        self.vehicle._record_ping(a[0] + (b[0] - a[0]) * share, a[1] + (b[1] - a[1]) * share)
        if arrived and arrived.state != 'done':
            self.arrive(arrived)
            self.wait_until = now + 15
        if self.at >= len(self.line) - 1:
            self.finish()


def prepare():
    trucks = []
    for name, rows in FLEET.items():
        company = env['res.company'].search([('name', '=', name)], limit=1)
        for shop in SHOPS:
            if not env['fleetops.customer'].search_count([('name', '=', shop), ('company_id', '=', company.id)]):
                env['fleetops.customer'].create({'name': shop, 'company_id': company.id})   # no address, so nobody gets an email
        trucks += [Truck(company, row) for row in rows]
    # the trips that were there from the start get the real roads too
    for trip in env['fleetops.shipment'].search([('route_source', '=', 'estimate')]):
        found = whole_road([p.name for p in trip._route_places()])
        if found:
            trip.write({'route_line': found[1], 'route_source': 'road'})
    return trucks


trucks = prepare()
env.cr.commit()
print('Live trips are running with %d vehicles.' % len(trucks), flush=True)
while True:
    for truck in trucks:
        try:
            truck.tick()
            env.cr.commit()
        except Exception as error:   # the demo goes on; most often two changes at the same moment
            env.cr.rollback()
            env.invalidate_all()
            truck.trip, truck.wait_until = None, time.time() + 20
            running = env['fleetops.shipment'].search([('vehicle_id', '=', truck.vehicle.id), ('status', '=', 'in_transit')], limit=1)
            if running:
                truck.follow(running)
            print('%s: %s' % (truck.vehicle.name, str(error)[:200]), flush=True)
    env.invalidate_all()
    time.sleep(TICK)
