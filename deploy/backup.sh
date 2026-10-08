#!/usr/bin/env bash
# Daily backup: database + uploaded files. Keeps 14 days.
set -euo pipefail
cd "$(dirname "$0")"
STAMP=$(date +%F-%H%M)
mkdir -p backups
docker compose -f docker-compose.prod.yml exec -T db pg_dump -U odoo -Fc fleet_ops > "backups/db-$STAMP.dump"
docker compose -f docker-compose.prod.yml run --rm --no-deps --entrypoint tar -v "$PWD/backups:/backup" odoo czf "/backup/files-$STAMP.tgz" -C /var/lib/odoo .
find backups -type f -mtime +14 -delete
echo "Backup written to deploy/backups ($STAMP). Copy it off this server too."
