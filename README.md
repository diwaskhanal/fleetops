# Fleet Ops — Fleet & Logistics Management (Odoo 19)

A multi-company fleet and logistics app built as one custom Odoo module (`fleetops`).
Customers book shipments online, managers approve and schedule them, drivers run trips from their phone,
and customers follow progress and download invoices.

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

## 2. Who uses it (roles)

| Role | How they log in | What they do |
|---|---|---|
| Owner | Odoo backend | Everything a manager does, plus team invites, reopening cancelled shipments, deleting cancelled ones |
| Manager | Odoo backend | Approve requests, create/assign shipments, handle delivery problems and inspections, maintenance, settings |
| Driver | Phone page `/fleet/driver` | Pre-trip inspection, stop-by-stop delivery with proof, report problems |
| Customer | Website portal `/fleet/my` | Book shipments, track them, download invoices |

Access control has four layers: groups, model access (`ir.model.access.csv`), record rules (`ir.rule`, company isolation),
and checks in views/Python (`groups=`, `write()`/`unlink()` overrides, controller checks).

## 3. Features

**Booking and approval**
- Customer portal booking with live price, preferred vehicle, and multi-stop routes (up to 10 stops).
- Each drop-off is linked to the pickup its cargo came from; kg (and boxes when given) must balance per pickup.
- Past dates blocked in the browser and on the server. Review page before anything is submitted.
- Staff approve a request in a dialog; the customer's preferred vehicle is locked; only free, licensed drivers are offered.

**Scheduling and availability**
- One overlap check (shipments + maintenance windows + driver licence type) powers the portal, the approval dialog,
  the shipment form dropdowns, and a final re-check when a shipment is confirmed.

**Shipments**
- Status flow Draft → Confirmed → In Transit → Delivered (Cancelled). Transitions are enforced; delivered shipments are locked.
- Cancelling needs a reason; only the owner can reopen, and only for "fixable" reasons.
- Customer search (name, phone, email, reference). Calendar, kanban, and list views.

**Billing**
- Estimate = fuel + rental − long-booking discount + handling. Duration is calculated from the schedule.
- Late charge: hours past the expected time (after a grace period) × hourly rate, capped at a % of the estimate; managers can waive it.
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

**Live location (optional per company; Fleet → Settings)**
- Off (default), Drivers' phones (while the trip page is open), or External GPS trackers.
- Managers see "Live now / Last seen N min ago"; customers see a map card for in-transit shipments.

**Notifications**
- In-app: dashboard "Needs your attention" box, to-dos, pop-ups. Customer emails (scheduled / on its way / delivered)
  are queued for sending once an outgoing mail server is configured.

## 4. Settings (Fleet → Settings)

Required proofs at drop-off, late-charge cap (%) and grace period (minutes), customer emails on/off,
tracking mode, and the tracker access key.

## 5. External tracker API

`POST /fleet/track/ping` with JSON `{"token": "<company key>", "plate": "<vehicle plate>", "lat": 27.7, "lng": 85.3}`.
Responses: 200 ok, 400 missing/invalid data, 403 wrong key or tracking not set to "External GPS trackers", 404 unknown plate.
Only the latest position is stored.

## 6. Key routes

`/fleet/my` (customer dashboard), `/fleet/my/requests`, `/fleet/my/requests/new`, `/fleet/my/shipments/<id>`,
`/fleet/my/shipments/<id>/invoice`, `/fleet/driver`, `/fleet/driver/history`, `/fleet/driver/trip/<id>`.

## 7. Code map

- `models/` shipment, shipment_request (+ approve wizard), shipment_stop (stops, delivery decisions), vehicle, driver,
  maintenance, inspection, delivery (settings), customer, invitations.
- `controllers/` customer_portal, driver_app, signup/invite controllers.
- `views/` backend views, QWeb portal and driver pages, invoice report. `security/` access and record rules.
- `static/src/` OWL dashboard and the reusable "hub" page component, plus portal styles.

## 8. How it was verified

Shell scripts that simulate flows inside a transaction and roll back (pricing, late charge, double booking, locking,
inspections, company isolation, invoice PDF, live-location states), plus an HTTP script that logs in as a customer and a driver
and fetches real pages. Camera, signature capture and phone GPS need a real phone browser to verify.

## 9. Known limits (be upfront about these)

- No automated unit tests.
- Booking is check-then-write; two managers confirming at the same instant could race (a database exclusion constraint would fix it).
- List pages load up to 300 records without pagination; availability checks loop per vehicle.
- No route history or geofencing; phone tracking only works while the driver's page is open.
- Camera, signature and location need HTTPS in production; barcode scanning works only in some mobile browsers; map tiles need internet.
- Emails need an outgoing mail server. No SMS. No payment tracking or Accounting integration (invoice is a document only).
- No rate limiting on public sign-up and tracker endpoints.

## 10. Five-minute demo script

1. Customer logs in → New Request → add 2 pickups and 3 drop-offs → see the live price and the late-charge warning → review → submit.
2. Manager: Requests → Approve (note the locked vehicle and filtered drivers) → shipment created and confirmed.
3. Driver (phone): dashboard → pre-trip inspection → start → arrive/pick up → deliver with signature and photo.
4. Show a failed pickup: manager decides in Fleet → Delivery issues; linked drop-off closes as "Nothing to deliver".
5. Customer: live progress timeline (and map if tracking is on) → download the invoice.
6. Manager: dashboard "Needs your attention", maintenance reminders, Fleet → Settings.
