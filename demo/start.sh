#!/usr/bin/env bash
# Starts the demo on http://localhost:8090. The first time it also makes the database and fills it with made-up data (a few minutes).
set -euo pipefail
cd "$(dirname "$0")/.."
compose() { docker compose -p fleetops-demo -f docker-compose.demo.yml "$@"; }
ask() { compose exec -T db psql -U odoo -d demo -Atc "$1" 2>/dev/null || true; }

compose up -d db
until compose exec -T db pg_isready -U odoo -q; do sleep 1; done

if [ "$(ask "SELECT 1 FROM ir_module_module WHERE name = 'fleetops' AND state = 'installed'")" != 1 ]; then
    echo 'Preparing the demo. This happens only once and takes a few minutes.'
    compose run --rm web odoo -d demo -i fleetops,payment_demo --stop-after-init --log-level=warn
fi
if [ "$(ask 'SELECT count(*) FROM fleetops_shipment')" = 0 ]; then
    compose run --rm -T web odoo shell -d demo --no-http --log-level=warn < demo/seed_demo.py
fi

compose up -d
printf 'Starting'
for _ in $(seq 90); do
    if curl -fs -o /dev/null http://localhost:8090/web/login; then
        printf '\n\nReady. Open http://localhost:8090/web/login and click a role.\n'
        exit 0
    fi
    printf '.'; sleep 2
done
printf '\nIt did not start in time. Look at: docker compose -p fleetops-demo -f docker-compose.demo.yml logs web\n'
exit 1
