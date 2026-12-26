# Fleet Ops

A website for transport companies, built with Odoo 19. Customers book online, the office plans the trip, drivers deliver with their phone,
and the invoice is ready at the end. Many companies can use the same installation without seeing each other.

[![A short film: a booking, the approval, the live map and the driver's phone](docs/demo.gif)](docs/demo.mp4)

[Watch the whole film (1 minute)](docs/demo.mp4). All people, companies and numbers in it are made up.

## Try it

You need [Docker](https://www.docker.com/products/docker-desktop/). Then:

```bash
bash demo/start.sh
```

The first start takes a few minutes. Open http://localhost:8090/web/login and click a role. There is nothing to fill in.

| Click | You see |
|---|---|
| Owner | Everything: money, team, roles, prices, subscription |
| Manager | The daily work: bookings, trips, vehicles, drivers |
| Marketing | Customers, ratings and announcements, but no money |
| Engineer | An example of a role that the owner made: vehicles, service, live map and tasks |
| Driver | Own trips, made for a phone |
| Customer | Booking, following a delivery, invoices |
| Fleet Ops team | The people who run the service: companies and plans |

No Docker? Open the demo in your browser. You need a free GitHub account:

[![Open in GitHub Codespaces](https://github.com/codespaces/badge.svg)](https://codespaces.new/diwaskhanal/fleetops?quickstart=1)

The first start takes some minutes. Then open the address of port 8090 under **Ports**. It runs in your own GitHub account and counts towards its free hours.

To let somebody without an account look around, right-click port 8090 under **Ports**, choose **Port Visibility → Public** and send them the address.
The address works while your codespace runs, and GitHub makes it private again after every restart.

## What it looks like

| | |
|---|---|
| ![Overview of the owner](docs/pictures/overview.jpg) **Overview.** What waits for an answer, and how business is going. | ![Booking form](docs/pictures/booking.jpg) **Booking.** Times first. A vehicle that is already booked cannot be chosen. |
| ![Live map](docs/pictures/live-map.jpg) **Live map.** Search by vehicle, plate or driver. | ![A role with switches](docs/pictures/roles.jpg) **Own roles.** The owner switches on what a role can see and do. |
| ![Approvals](docs/pictures/approvals.jpg) **Approvals.** The best free vehicle and driver are already chosen. | ![Start page of the engineer](docs/pictures/engineer.jpg) **The same website as an engineer.** Only what is switched on. |
| ![Task board](docs/pictures/task-board.jpg) **Task board.** Plans of the company. | ![Reports](docs/pictures/reports.jpg) **Reports.** Income, costs and what is left. |

<p><img src="docs/pictures/driver-phone.jpg" width="260" alt="The driver's page with the next stop and one large button"/> <img src="docs/pictures/customer-phone.jpg" width="260" alt="The customer follows the delivery"/></p>

## 1. Running it

- Stack: Odoo 19 Community, PostgreSQL, Docker Compose (services `web` and `db`).
- Module folder: `custom_addons/fleetops`. Database name used in development: `fleet_ops`. Web: http://localhost:8069

```bash
docker compose up -d                       # start
docker compose restart web                 # restart after changes

# Upgrade the module after changing code (use "run", NOT "exec"):
docker compose run --rm web odoo -u fleetops -d fleet_ops --stop-after-init

# Run a Python check against the database (rolls back if you call env.cr.rollback()):
docker compose run --rm -T web odoo shell -d fleet_ops --no-http
```

Why `run` and not `exec`: `exec` skips the container's startup script and cannot reach the database.

### The demo

`demo/start.sh` uses its own database and never touches the normal one. The one-click buttons only exist in the database called `demo`.
A second company has the same accounts with `terai` instead of `himal` (for example `owner@terai.test`); the password is at the top of
`demo/seed_demo.py`. All names, faces and receipts are made up. Everybody who opens it can sign in as owner, so never put real data in it. Odoo's own administrator cannot sign in, and the database pages are off.
In Codespaces the data goes back to the start every time; at home, `DEMO_RESET=1 bash demo/start.sh` does the same.
Remove it with all its data: `docker compose -p fleetops-demo -f docker-compose.demo.yml down -v`.

### Tests

```bash
docker compose run --rm web odoo -d fleetops_test -i fleetops --test-tags /fleetops --stop-after-init
```

## 2. Who uses it (roles)

| Role | How they log in | What they do |
|---|---|---|
| Platform admin | Website `/fleet/platform` | Plans, companies, subscription invoices. Sees how much a company uses, not its shipments or customers |
| Owner | Website `/fleet/admin` | Everything a manager does, plus subscription, online payments, prices, Google distances, team invites, reopening cancelled shipments, deleting cancelled ones |
| Manager | Website `/fleet/admin` | Approve requests, create/assign shipments, handle delivery problems and inspections, maintenance, settings |
| Marketing | Website `/fleet/admin` | Customers, invitations, reviews, reports without money, announcements to customers |
| Own role | Website `/fleet/admin` | What the owner switched on for it, for example "Engineer" |
| Driver | Phone page `/fleet/driver` | Pre-trip inspection, stop-by-stop delivery with proof, report problems |
| Customer | Website portal `/fleet/my` | Book shipments, track them, download invoices |

Access control has four layers: groups, model access (`ir.model.access.csv`), record rules (`ir.rule`, company isolation),
and checks in views/Python (`groups=`, `write()`/`unlink()` overrides, controller checks).

Everybody works on the website. The same screens still exist inside Odoo (`/odoo`), but nobody needs them for daily work.

## 3. Features

**Admin on the website**
- `/fleet/admin`: overview, approvals, live map, shipments (with bookings and problems), vehicles (with service, checks and documents),
  people (drivers, loading crew, team), customers, money (invoices, payments, costs), reports and settings. Vehicles, drivers and crew have photos.
- The live map shows where a vehicle goes: search by vehicle, plate or driver, and click one for its route, stops and arrival time.
- Shipments, bookings, service and announcements can be shown as a list or as a board with columns. Cards move by dragging, or with the menu on the card.
- Task board (owners, and own roles that may use it): plans of the company, from "To do" to "Done", with "On hold" and "Blocked".
- `/fleet/platform`: companies, subscription invoices, plans and settings of the service.
- Every page runs with the rights of the person who is signed in, so the access rules of the models decide, not the page.

**Own roles**
- `/fleet/admin/roles` (owners only): make a role and switch on what it can see and do, in 15 switches. Everything is off at first.
- Every switch is an access group with its own lines in the access table. What is off is closed everywhere, not only hidden in the menu. A change counts at once.
- The team, roles, prices, payment accounts and the subscription always stay with owners. "See shipments" includes customer names, prices and payments.

**Search and bell**
- The search box in the top bar finds pages and records. Everybody finds only what they can open.
- The bell counts what waits for an answer, new messages and news, for example "You have a new trip" or "Your booking was approved". Lines are deleted after 60 days.

**Messages and announcements**
- `/fleet/chat`: rooms for everyone, drivers, managers and marketing, groups, two people, and one conversation between each customer and the office.
  Only the people in a conversation can read it. The tables have no direct access; each method checks the person first. New messages appear by asking the server every few seconds.
- Announcements go to the team or to customers, as a message here, as an email, or both; now, at a planned time, or every year. Marketing can write to customers only.
  Emails to customers have a "no more news" link. "Open in WhatsApp" only opens WhatsApp with the text filled in; nothing is sent through WhatsApp by the system.
- AI writing uses the company's own OpenAI key (Settings, AI writing). It writes drafts and never sends. OpenAI gets the topic, tone, kind of reader and company name, no personal data from the system.

**Marketing**
- Overview, customers, invitations, "Keep in touch" (quiet and new customers), reviews, reports and announcements. No money, staff, vehicles or single shipments.

**Booking and approval**
- Customer portal booking with live price, preferred vehicle, and multi-stop routes (up to 10 stops).
- The times come first. Vehicles that are booked, asked for by another waiting booking, or in the workshop at those times cannot be chosen, by customers or by staff.
- Customers do not choose a driver, but can ask for the same one as last time. The manager sees the wish and decides.
- Each drop-off is linked to the pickup its cargo came from; kg (and boxes when given) must balance per pickup.
- Past dates blocked in the browser and on the server. Review page before anything is submitted.
- Staff approve a request in a dialog; the customer's preferred vehicle is locked; only free, licensed drivers are offered.

**Scheduling and availability**
- One overlap check (shipments + maintenance windows + driver licence type) powers the portal, the approval dialog,
  the shipment form dropdowns, and a final re-check when a shipment is confirmed or starts.
- A planned shipment already keeps its vehicle and driver. Busy ones cannot be picked, and the form says which shipment they are on.

**Shipments**
- Status flow Planned → Confirmed → On the road → Delivered (Cancelled). Transitions are enforced; delivered shipments are locked.
- Cancelling needs a reason; only the owner can reopen, and only for "fixable" reasons.
- Customer search (name, phone, email, reference). Calendar, kanban, and list views.

**Billing**
- Estimate = fuel + rental − long-booking discount + handling. Duration is calculated from the schedule.
- Late charge: hours past the expected time (after a grace period) × hourly rate, capped at a % of the estimate; managers can waive it.
- Every company sets its own currency, tax, fuel price, rates and discounts. An agreed price does not change when settings change.
- Customers can pay online. The owner connects the company's own payment provider; the money goes straight to the company.
- Payments cannot be edited or deleted, only cancelled by the owner with a reason. Online refunds are recorded automatically.
- PDF invoice per delivered shipment (staff button; customer download).

**Drivers**
- Per-company pre-trip checklist; critical problems block the trip until a manager overrides or reassigns the vehicle.
- Stops must be done in order. Proof per drop-off (signature, photo, recipient name/phone, barcode) is configurable.
- "Could not deliver/pick up": the manager decides (skip, wait, retry later, return cargo); the driver may skip after 15 minutes with no reply.
- A failed pickup automatically closes its linked drop-offs as "Nothing to deliver".

**Maintenance**
- Per-vehicle schedule by months/days and/or km, tracked parts, odometer updated on delivery.
- Daily cron creates planned jobs and sends staged reminders (30 days managers only, 7, 2, 0 days, overdue).

**Customers and team**
- Invitation links (single-use, expiring) for customers and team members; drivers get a linked driver record automatically.

**Subscription (the service itself)**
- Public page `/fleet/pricing`, sign-up with a free trial, plans with limits (vehicles, drivers, shipments per month) and features.
- An invoice every month, 7 days before the period ends. Not paid: 7 days of grace, then no new work can be added; running trips go on.
- The owner upgrades, downgrades, pays or stops on `/fleet/billing`.
- Automatic payment is off until the owner ticks it while paying. The monthly invoice is then paid on its due date, never earlier and
  never twice. A refused card is tried again two times, two days apart; then automatic payment is switched off. Upgrades are never charged automatically.
- The platform team decides on `/fleet/platform/settings` if cards can be saved. The payment provider must support it.
- New accounts must confirm their email address before the first sign-in. This works once an outgoing mail server is set up.

**Places, routes and maps**
- Places have a position on the map. Customers can add private places of their own.
- Distances are calculated from the map, and the best order of stops can be suggested (pickups always come before their drop-offs).
- Optional per company: road distances from Google (Settings → Distances). The owner adds the company's own Google key and a daily limit
  (100 a day unless changed). Google may charge for it. When the limit is reached or Google does not answer, the normal way below is used.
- Without Google or a routing server, distances are estimates: straight line x a road factor.
  Set `fleetops.routing_url` (OSRM) for real roads and `fleetops.tile_url` for your own map tiles (System Parameters).

**Costs and documents**
- Drivers send fuel, toll and other costs with a photo of the receipt; managers approve them. Report: income and costs per vehicle.
- Insurance, permits and licences with reminders before they run out.

**Privacy**
- Companies cannot see each other's staff, contacts, places, vehicles or shipments. Drivers see only their own trips, without prices.
- Customers can change and download their data and ask for it to be erased. The owner erases it; invoice amounts stay.
- Limits on repeated sign-up and booking attempts.

**Live location (optional per company; Settings → Live location)**
- Off (default), Drivers' phones (while the trip page is open), or External GPS trackers.
- Managers see "Live now / Last seen N min ago"; customers see a map card for in-transit shipments.

**Notifications**
- In-app: to-dos on the overview. Customer emails (scheduled / on its way / delivered)
  are queued for sending once an outgoing mail server is configured.

## 4. Settings (`/fleet/admin/settings`)

Prices, online payments, Google distances, messages, required proofs at drop-off, late-charge cap (%) and grace period (minutes), customer emails on/off,
tracking mode, and the tracker access key.

## 5. External tracker API

`POST /fleet/track/ping` with JSON `{"token": "<company key>", "plate": "<vehicle plate>", "lat": 27.7, "lng": 85.3}`.
Responses: 200 ok, 400 missing/invalid data, 403 wrong key or tracking not set to "External GPS trackers", 404 unknown plate.
Only the latest position is stored.

## 6. Key routes

`/fleet/admin`, `/fleet/platform`, `/fleet/billing`, `/fleet/confirm`,
`/fleet/my` (customer dashboard), `/fleet/my/requests`, `/fleet/my/requests/new`, `/fleet/my/shipments/<id>`,
`/fleet/my/shipments/<id>/invoice`, `/fleet/driver`, `/fleet/driver/history`, `/fleet/driver/trip/<id>`.

## 7. Code map

- `models/` shipment, shipment_request (+ approve wizard), shipment_stop (stops, delivery decisions), vehicle, driver,
  maintenance, inspection, delivery (settings), customer, invitations.
- `controllers/` admin_engine (draws every admin page from a description), admin_sections (the descriptions), admin, platform, customer_portal, driver_app, signup/invite controllers.
- `views/` backend views, QWeb portal and driver pages, invoice report. `security/` access and record rules.
- `static/src/` OWL dashboard and the reusable "hub" page component, plus portal styles.

## 8. How it was verified

202 automated tests: booking rules, own roles (every switch alone, on every page), separation of companies, roles, prices and tax, route order, payments (recorded once, right amount, refunds),
subscription from trial to pause and back, reminders, erasing personal data, automatic payments, email confirmation, Google distances (with made-up answers), and the real web pages for each type of user.
The upgrade from version 1 was tested on a small made-up database. The main pages were also checked by hand in a browser.

## 9. Known limits

- The public address of a codespace was tested on a normal computer only, not on GitHub yet.
- Plan prices are examples.
- Online and automatic payments were tested with Odoo's demo provider only, never with a real card.
- Google distances were tested with made-up answers, never with a real key.
- eSewa and Khalti are not included.
- The privacy page and the terms are drafts and need a legal check.
- Emails need an outgoing mail server, SMS needs a provider. Without a mail server, email addresses are not confirmed.
- OpenStreetMap's public tiles are for light use. A busy service needs its own tile provider.
- Phone tracking works only while the driver's page is open. Camera, signature and location need HTTPS and were not tested on a real phone.
- No accounting integration.

## 10. Five-minute demo script

1. Customer logs in → New Request → add 2 pickups and 3 drop-offs → see the live price and the late-charge warning → review → submit.
2. Manager: Requests → Approve (note the locked vehicle and filtered drivers) → shipment created and confirmed.
3. Driver (phone): dashboard → pre-trip inspection → start → arrive/pick up → deliver with signature and photo.
4. Show a failed pickup: manager decides in Delivery problems; linked drop-off closes as "Nothing to deliver".
5. Customer: live progress timeline (and map if tracking is on) → download the invoice.
6. Manager: overview, maintenance reminders, Settings.

## Licence

LGPL-3, as written in the module's manifest. Maps: © OpenStreetMap contributors.
