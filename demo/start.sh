#!/usr/bin/env bash
# Starts the demo on http://localhost:8090. The first time it also makes the database and fills it with made-up data (a few minutes).
set -euo pipefail
cd "$(dirname "$0")/.."
PORT=${DEMO_PORT:-8090}         # another port: DEMO_PORT=8095 demo/start.sh
NAME=${DEMO_NAME:-fleetops-demo}
compose() { docker compose -p "$NAME" -f docker-compose.demo.yml "$@"; }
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

# Nobody signs in as Odoo's own administrator: that account comes with a known password. The demo does not need it.
compose exec -T db psql -q -U odoo -d demo -c "UPDATE res_users SET password = NULL WHERE login = 'admin'"

# A demo that strangers use starts clean every time. Codespaces does this; at home: DEMO_RESET=1 bash demo/start.sh
if [ -n "${DEMO_RESET:-${CODESPACES:-}}" ]; then
    compose stop web traffic >/dev/null 2>&1 || true
    files() { compose run --rm -T --no-deps --entrypoint sh web -c "cd /var/lib/odoo/filestore && rm -rf $2 && cp -a $1 $2"; }
    if [ "$(compose exec -T db psql -U odoo -d postgres -Atc "SELECT 1 FROM pg_database WHERE datname = 'demo_clean'")" = 1 ]; then
        echo 'Putting the clean demo data back.'
        compose exec -T db dropdb -U odoo --force demo
        compose exec -T db createdb -U odoo -T demo_clean demo
        files demo_clean demo
    else
        compose exec -T db createdb -U odoo -T demo demo_clean
        files demo demo_clean
    fi
fi

# Invitation links in the demo use this address
ADDRESS="http://localhost:$PORT"
if [ -n "${CODESPACE_NAME:-}" ]; then
    ADDRESS="https://$CODESPACE_NAME-$PORT.${GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN:-app.github.dev}"
fi
compose exec -T db psql -q -U odoo -d demo -c "UPDATE ir_config_parameter SET value = '$ADDRESS' WHERE key = 'web.base.url'"

compose up -d
printf 'Starting'
for _ in $(seq 90); do
    if curl -fs -o /dev/null "http://localhost:$PORT/web/login"; then
        printf '\n\nReady. Open %s/web/login and click a role.\n' "$ADDRESS"
        exit 0
    fi
    printf '.'; sleep 2
done
printf '\nIt did not start in time. Look at: docker compose -p %s -f docker-compose.demo.yml logs web\n' "$NAME"
exit 1
