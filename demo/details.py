"""Pictures, crew, service plans, receipts and the one-click sign-in of the demo.

seed_demo.py runs this at the end. It can also be run again on an existing demo; what is there already stays."""
import base64
import io
import json
import os
from datetime import timedelta

from PIL import Image, ImageDraw, ImageFont

from odoo import fields

if env.cr.dbname != 'demo':
    raise SystemExit('This is only for the demo database.')
FOLDER = '/mnt/demo/pictures/'
TODAY = fields.Date.context_today(env.user)


def photo(name):
    path = FOLDER + name + '.jpg'
    return base64.b64encode(open(path, 'rb').read()) if os.path.exists(path) else False


def font(size, bold=False):
    return ImageFont.truetype('/usr/share/fonts/truetype/dejavu/DejaVuSans%s.ttf' % ('-Bold' if bold else ''), size)


def receipt(cost):
    """A made-up bill for a made-up cost."""
    shop = {'fuel': 'Sajha Fuel Station', 'toll': 'Highway Toll Plaza', 'parking': 'City Parking', 'repair': 'Roadside Garage'}.get(cost.category, 'Receipt')
    rows = [('Date', cost.date.strftime('%d %b %Y')), ('Vehicle', cost.vehicle_id.license_plate)]
    if cost.litres:
        rows += [('Diesel', '%.1f litres' % cost.litres), ('Per litre', 'Rs %.2f' % (cost.amount / cost.litres)), ('Km on the clock', '{:,.0f}'.format(cost.odometer_km))]
    paper = Image.new('RGB', (600, 800), '#cfc8e0')
    draw = ImageDraw.Draw(paper)
    draw.rectangle((50, 40, 550, 760), fill='#fffdf7')
    draw.text((300, 100), shop, font=font(34, True), fill='#1c1730', anchor='mm')
    draw.text((300, 146), 'DEMO RECEIPT', font=font(18), fill='#635d75', anchor='mm')
    draw.line((90, 185, 510, 185), fill='#1c1730', width=2)
    for i, (name, value) in enumerate(rows):
        draw.text((90, 220 + i * 58), name, font=font(24), fill='#37324a')
        draw.text((510, 220 + i * 58), value, font=font(24), fill='#37324a', anchor='ra')
    draw.line((90, 560, 510, 560), fill='#1c1730', width=2)
    draw.text((90, 590), 'Total', font=font(34, True), fill='#1c1730')
    draw.text((510, 590), 'Rs {:,.2f}'.format(cost.amount), font=font(34, True), fill='#1c1730', anchor='ra')
    draw.text((300, 710), 'Thank you, drive safely', font=font(20), fill='#635d75', anchor='mm')
    out = io.BytesIO()
    paper.save(out, 'JPEG', quality=80)
    return base64.b64encode(out.getvalue())


# ---- pictures of vehicles and drivers ----
LOOKS = {'truck': ('truck-blue', 'truck-green', 'truck-red', 'truck-orange'), 'van': ('van-white', 'van-yellow'), 'bike': ('bike-blue',)}
for company in env['res.company'].search([('name', 'in', ('Himal Cargo', 'Terai Movers'))]):
    own = [('company_id', '=', company.id)]
    for kind, looks in LOOKS.items():
        for i, vehicle in enumerate(env['fleetops.vehicle'].search(own + [('vehicle_type', '=', kind)], order='id')):
            if not vehicle.photo:
                vehicle.photo = photo(looks[i % len(looks)])
    for i, driver in enumerate(env['fleetops.driver'].search(own, order='id')):
        driver.write({'photo': driver.photo or photo(driver.name.split()[0].lower()), 'phone': driver.phone or '98%08d' % (41200000 + company.id * 1000 + i * 37)})

    # ---- who loads, where and when ----
    places = {p.name: p for p in env['fleetops.location'].search([('company_id', '=', False), ('customer_id', '=', False)])}
    crew = [('Hari Thapa', 'leader', 'Kathmandu', 'Sunday to Friday, 6 am to 2 pm', 6), ('Maya Gurung', 'loader', 'Kathmandu', 'Sunday to Friday, 6 am to 2 pm', 3),
            ('Gopal Shah', 'forklift', 'Birgunj', 'Sunday to Friday, 8 am to 4 pm', 4), ('Laxmi Rai', 'keeper', 'Kathmandu', 'Sunday to Friday, 9 am to 5 pm', 5),
            ('Bishnu Karki', 'loader', 'Pokhara', 'Sunday to Friday, 7 am to 3 pm', 2), ('Santosh Lama', 'loader', 'Birgunj', 'Nights, 8 pm to 4 am', 1),
            ('Devi Magar', 'loader', 'Bhaktapur', 'Monday to Saturday, 7 am to 3 pm', 1), ('Krishna Yadav', 'leader', 'Biratnagar', 'Sunday to Friday, 7 am to 3 pm', 7)]
    for i, (name, job, place, shift, years) in enumerate(crew):
        first = name.split()[0]
        person = env['fleetops.loader'].search(own + [('name', 'in', (first, name))], limit=1) or env['fleetops.loader'].create({'name': name, 'company_id': company.id})
        if not person.photo:
            person.write({'name': name, 'job': job, 'place_id': places[place].id if place in places else False, 'shift': shift, 'photo': photo(first.lower()),
                          'phone': '97%08d' % (45300000 + company.id * 1000 + i * 53), 'since': fields.Date.subtract(TODAY, years=years, days=i * 40)})

    # ---- service plans: one is late, one is soon, the others are fine ----
    for i, vehicle in enumerate(env['fleetops.vehicle'].search(own, order='id')):
        if not vehicle.last_service_date:
            ago, km = ((190, 9800), (165, 8900), (60, 3100), (95, 4200), (20, 900))[i % 5]
            vehicle.write({'odometer_km': max(vehicle.odometer_km, 24000 + i * 3700), 'maint_interval_months': 6, 'maint_interval_km': 10000, 'last_service_date': TODAY - timedelta(days=ago)})
            vehicle.last_service_km = vehicle.odometer_km - km
    if not env['fleetops.maintenance'].search_count(own):
        some = env['fleetops.vehicle'].search(own, order='id', limit=4)
        for vehicle, name, kind, start, end, cost, state in (
                (some[1], 'Oil and filter change', 'preventive', 12, 13, 0, 'planned'), (some[0], 'New brake pads', 'repair', -40, -39, 14500, 'done'),
                (some[3], 'Chain and tyres', 'repair', -75, -74, 6200, 'done')):
            env['fleetops.maintenance'].create({'name': name, 'vehicle_id': vehicle.id, 'maintenance_type': kind, 'description': name, 'cost': cost, 'status': state,
                                                'currency_id': env.ref('base.NPR').id, 'start_date': TODAY + timedelta(days=start), 'end_date': TODAY + timedelta(days=end)})

    # ---- costs that wait for a yes ----
    truck = env['fleetops.vehicle'].search(own + [('vehicle_type', '=', 'truck')], order='id', limit=1)
    driver = env['fleetops.driver'].search(own + [('user_id', '!=', False)], order='id', limit=1)
    if not env['fleetops.expense'].search_count(own + [('category', '=', 'toll')]):
        common = {'company_id': company.id, 'vehicle_id': truck.id, 'driver_id': driver.id}
        env['fleetops.expense'].create([
            dict(common, category='fuel', amount=11050, litres=65, odometer_km=truck.odometer_km - 700, date=TODAY - timedelta(days=9), state='approved'),
            dict(common, category='fuel', amount=10540, litres=62, odometer_km=truck.odometer_km - 330, date=TODAY - timedelta(days=2), state='submitted', note='Full tank before Pokhara'),
            dict(common, category='fuel', amount=16500, litres=66, odometer_km=truck.odometer_km - 130, date=TODAY - timedelta(days=1), state='submitted'),
            dict(common, category='toll', amount=350, date=TODAY - timedelta(days=1), state='submitted')])
    for cost in env['fleetops.expense'].search(own + ['|', ('state', '=', 'submitted'), ('category', '=', 'toll')]):
        if not cost.receipt and cost.category != 'toll':
            cost.write({'receipt': receipt(cost), 'receipt_filename': 'receipt.jpg'})

# The trip that waits for the demo driver has not loaded yet, so its van stands near the pickup.
for van in env['fleetops.vehicle'].search([('name', '=', 'Force Traveller')]):
    if round(van.last_lat, 2) == 27.81:
        van.write({'last_lat': 27.7135, 'last_lng': 85.3105, 'last_ping_at': fields.Datetime.now()})

# ---- one click to sign in ----
source = open('/mnt/demo/seed_demo.py').read()
word = source.split("PASSWORD = '", 1)[1].split("'", 1)[0]
company = env['res.users'].search([('login', '=', 'owner@himal.test')]).company_id
if not env['fleetops.role'].search_count([('company_id', '=', company.id)]):
    role = env['fleetops.role'].create({'name': 'Engineer', 'note': 'Looks after the vehicles', 'company_id': company.id,
                                        'can_vehicles_edit': True, 'can_road': True, 'can_live': True, 'can_tasks': True})
    engineer = env['res.users'].with_context(no_reset_password=True).create({
        'name': 'Himal Engineer', 'login': 'engineer@himal.test', 'email': 'engineer@himal.test', 'password': word, 'tz': 'Asia/Kathmandu',
        'company_id': company.id, 'company_ids': [(6, 0, company.ids)], 'group_ids': [(6, 0, [env.ref('fleetops.group_fleetops_custom').id])]})
    engineer._fleetops_take_role(role)
env['ir.config_parameter'].sudo().set_param('fleetops.demo_accounts', json.dumps([
    {'login': login, 'label': label, 'text': text, 'word': word} for login, label, text in (
        ('owner@himal.test', 'Owner', 'Sees everything'), ('manager@himal.test', 'Manager', 'Runs the daily work'),
        ('marketing@himal.test', 'Marketing', 'Customers and ratings'), ('engineer@himal.test', 'Engineer', 'A role the owner made'),
        ('driver@himal.test', 'Driver', 'Own trips, on a phone'),
        ('customer@himal.test', 'Customer', 'Books and follows deliveries'), ('platform@demo.test', 'Fleet Ops team', 'Runs the service'))]))
env.cr.commit()
env.registry.signal_changes()
print('Pictures and details are ready.')

# ---- messages, plans of the owner and announcements ----
himal = env['res.users'].search([('login', '=', 'owner@himal.test')]).company_id
if himal and not env['fleetops.task'].search_count([('company_id', '=', himal.id)]):
    who = {key: env['res.users'].search([('login', '=', key + '@himal.test')]) for key in ('owner', 'manager', 'marketing', 'driver', 'customer')}
    own = {'company_id': himal.id}
    env['fleetops.task'].create([dict(own, name=name, state=state, area=area, note=note, important=important, user_id=who[person].id, date_due=TODAY + timedelta(days=days) if days else False)
                                 for name, state, area, note, important, person, days in (
        ('Open a small depot in Pokhara', 'doing', 'other', 'Two places visited. The one near the bus park has room for four trucks.', True, 'owner', 45),
        ('Buy an electric van for city trips', 'todo', 'vehicles', 'Compare the price per km with the diesel vans first.', False, 'manager', 80),
        ('Hire two drivers before the season', 'doing', 'people', '', True, 'manager', 20),
        ('Yearly insurance offer', 'waiting', 'money', 'Waiting for the answer of the second insurer.', False, 'owner', 12),
        ('Regular customers get a fixed price', 'todo', 'customers', '', False, 'marketing', 0),
        ('New photo proof for every delivery', 'done', 'other', '', False, 'manager', 0))])
    Chat = env['fleetops.chat']

    def talk(chat, *lines):
        for person, text in lines:
            chat._say(who[person], text)
    talk(Chat._room(himal, 'everyone'), ('owner', 'Good morning everybody. Thank you for the great work this week.'), ('driver', 'Thank you! The new route sheet helps a lot.'),
         ('manager', 'The office closes at 3 PM on Friday. Please send your receipts before that.'))
    talk(Chat._room(himal, 'managers'), ('owner', 'Can we take four more loads to Birgunj this month?'), ('manager', 'Yes, if Bikash takes the second truck. I will plan it.'))
    talk(Chat._room(himal, 'drivers'), ('driver', 'Slow traffic near Naubise today, better leave early.'))
    talk(Chat._start(who['manager'], who['driver']), ('manager', 'Is the van clean for tomorrow?'), ('driver', 'Yes, washed and full tank.'))
    customer = env['fleetops.customer'].search([('user_id', '=', who['customer'].id)], limit=1)
    talk(Chat._for_customer(customer), ('customer', 'Hello, can the driver call before arriving?'), ('manager', 'Of course. I added a note for the driver.'))
    quiet = env['fleetops.customer'].create([dict(own, name=name, phone=phone) for name, phone in (('Mustang Apples', '9800000021'), ('Janaki Handicraft', '9800000022'))])
    News = env['fleetops.news']
    festival = dict(own, tone='warm', language='English')
    News.with_user(who['marketing']).create([
        dict(festival, about='Happy New Year', name='A happy new year from all of us', audience='customers', every_year=True, send_at=fields.Datetime.now().replace(month=12, day=31, hour=3, minute=15, second=0),
             body='Dear {name},\n\nthank you for trusting us with your deliveries this year. We wish you and your family health, peace and good business.\n\nYour team at Himal Cargo'),
        dict(festival, about='We miss them', name='It has been a while', audience='customers_new', body='Hello {name},\n\nwe would love to carry your first load. Write to us here and we find a good time together.\n\nHimal Cargo')])
    News.with_user(who['owner']).create(dict(own, tone='friendly', about='More loads this month because we are behind our goal', name='Let us catch up together', audience='drivers',
        body='Hi {name},\n\nwe are a little behind our goal, so there will be more loads this month. Thank you for your help. Rest times stay as they are: safety first.\n\nHimal Cargo'))
    env.cr.commit()
    env.registry.signal_changes()
    print('Messages, plans and announcements are ready.')

# The seeded history would ring the bell hundreds of times: only the newest three lines of each person stay.
for person in env['fleetops.notice'].search([]).user_id:
    env['fleetops.notice'].search([('user_id', '=', person.id)], offset=3).unlink()
env.cr.commit()
