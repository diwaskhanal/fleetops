from odoo import http
from odoo.http import request

from .admin_engine import has_role

OFFICE = [
    ('Plan a shipment', 'Open Shipments and choose New shipment. Pick the customer, the times and the stops. Leave vehicle and driver empty and the best free ones are chosen for you. A vehicle or driver that is busy at that time cannot be chosen. Save, then Confirm.', '/fleet/admin/shipments/new'),
    ('Approve a booking', 'Customers book online. They wait under Approvals with the best vehicle and driver already chosen. One click on Approve is enough, or choose others.', '/fleet/admin/approvals'),
    ('See where everybody is', 'The live map shows vehicles that share their position. Search for a vehicle, a plate or a driver, and click it to see where it is going, its stops and when it arrives.', '/fleet/admin/map'),
    ('Solve a delivery problem', 'When a driver cannot deliver, it shows up under Approvals. Choose what should happen and the driver sees it at once.', '/fleet/admin/issues'),
    ('Who loaded which boxes', 'Add your loading crew once, under People, with their photo and the place where they work. Drivers then tick who loaded and count the boxes. You see it on the shipment, and you get a reminder when a count is different.', '/fleet/admin/crew'),
    ('Say yes to costs', 'Drivers pay for fuel and tolls and send the receipt from their phone. You find them under Money, Costs. We point out what looks unusual, for example a high price per litre. Compare the receipt with the amount, then approve.', '/fleet/admin/costs'),
    ('Never miss a service', 'Set on the vehicle after how many months or km it needs a service. The visit then appears under Vehicles, Service and repairs, on its own.', '/fleet/admin/vehicles'),
    ('Insurance and licences', 'Add papers with their end date under Vehicles, Documents. You are reminded before they run out.', '/fleet/admin/documents'),
    ('Get paid', 'Every delivered shipment has an invoice. Open it to print it or to record a payment. Customers can also pay online if you switch that on.', '/fleet/admin/invoices'),
    ('See how business is going', 'Reports show money, deliveries, drivers and fuel. Use Print to put a page on paper or save it as a PDF.', '/fleet/admin/reports'),
    ('Write to each other', 'Open Messages. Some rooms are only for one group, and under the name you see who can read along. New message starts a talk with one person, or a group.', '/fleet/chat'),
    ('Tell many people at once', 'Announcements go to the team or to customers, as a message here, as an email, or both. Send them now or plan them, for example for a festival. AI can write the words if an owner adds an OpenAI key in Settings.', '/fleet/admin/news'),
    ('Find something', 'Type in the search box at the top: a name, a number, a place or a page. The bell next to it shows what waits for you, new messages and news.', None),
    ('Boards', 'Shipments, bookings, service and announcements can be shown as a board. Choose Board next to the filters. Drag a card to the next column, or use the three dots on the card.', '/fleet/admin/shipments?view=board'),
    ('Change prices', 'Set fuel price, day and hour rates, tax and discounts under Settings.', '/fleet/admin/settings/prices'),
]
MARKETING = [
    ('Invite a customer', 'Open the customer and choose Make an invitation link. Copy the link and send it. The customer can then book online.', '/fleet/admin/customers'),
    ('See what customers think', 'Ratings shows the stars and words customers gave after a delivery.', '/fleet/admin/reviews'),
    ('Bring quiet customers back', 'Keep in touch shows who has not ordered for 60 days and who never ordered. Write to them opens a new announcement for exactly these customers.', '/fleet/admin/keep'),
    ('Write to each other', 'Open Messages. Some rooms are only for one group, and under the name you see who can read along. New message starts a talk with one person, or a group.', '/fleet/chat'),
    ('Tell many people at once', 'Announcements go to the team or to customers, as a message here, as an email, or both. Send them now or plan them, for example for a festival. AI can write the words if an owner adds an OpenAI key in Settings.', '/fleet/admin/news'),
    ('See how deliveries go', 'Deliveries shows the busiest routes, the best customers and how many trips were on time.', '/fleet/admin/reports?view=deliveries'),
]
OWNER = [('Make your own roles', 'Under People, Roles you add a role such as Engineer and switch on what it can see and do. Everything else stays closed. Then give it to somebody under Team, or choose it in an invitation.', '/fleet/admin/roles'),
         ('Invite your team', 'Send an invitation to managers and drivers under People, Team. They choose their own password.', '/fleet/admin/team'),
         ('Plan what your company wants to do', 'The task board is for owners, and for own roles that may use it. Add a card for every plan and move it when it goes on.', '/fleet/admin/tasks')]
DRIVER = [
    ('Start a trip', 'Open the trip on your start page and check the vehicle first. Then choose Start.', '/fleet/driver'),
    ('At a stop', 'Choose "I have arrived". At a pickup, tick who loaded and count the boxes. At a drop-off, take the photo and the signature.', None),
    ('Something is wrong', 'Open "Could not deliver", choose what happened and send it. Your manager decides and you see the answer on the trip.', None),
    ('Send a fuel bill', 'Open Costs, fill in amount, litres and odometer, and take a photo of the bill.', '/fleet/driver/costs'),
    ('Write to each other', 'Open Messages. Some rooms are only for one group, and under the name you see who can read along. New message starts a talk with one person, or a group.', '/fleet/chat'),
]
CUSTOMER = [
    ('Book a delivery', 'Open New booking, choose the places and times, and see the price before you send it.', '/fleet/my/requests/new'),
    ('Follow a delivery', 'Open it on your start page. You see the next stop, the expected arrival and, if shared, the vehicle on the map.', '/fleet/my'),
    ('Pay and get the invoice', 'Open a delivered shipment to download the invoice. If online payment is on, you can also pay there.', '/fleet/my'),
    ('Ask the office something', 'Open Messages and write. Only you and the office can read it.', '/fleet/chat'),
    ('Tell us how it went', 'After delivery, give one to five stars on the page of the shipment.', None),
]


class FleetopsHelp(http.Controller):

    @http.route('/fleet/help', type='http', auth='user', website=True, methods=['GET'], sitemap=False)
    def help(self, **kw):
        user = request.env.user
        if any(has_role(user, r) for r in ('manager', 'marketing', 'custom')):
            return request.redirect('/fleet/admin/help')
        driver = has_role(user, 'driver')
        return request.render('fleetops.help_page', {'topics': DRIVER if driver else CUSTOMER})
