#!/usr/bin/env bash
# One-time setup of the demo Redash: metadata DB, admin user, data source, saved queries.
set -euo pipefail
cd "$(dirname "$0")"
DC="docker compose -f docker-compose.yml"
ADMIN_EMAIL="admin@example.com"
ADMIN_PASSWORD="admin1234"

[ -f ../demo/seed.sql ] || python3 ../demo/seed.py

echo "==> Starting databases"
$DC up -d redash-db analytics-db redis
sleep 5

echo "==> Creating Redash metadata tables"
$DC run --rm server create_db

echo "==> Creating admin user ($ADMIN_EMAIL / $ADMIN_PASSWORD)"
$DC run --rm server manage users create_root "$ADMIN_EMAIL" "Admin" --password "$ADMIN_PASSWORD" --org default

echo "==> Registering the analytics database (read-only role)"
$DC run --rm server manage ds new analytics --type pg \
  --options '{"host":"analytics-db","port":5432,"user":"readonly","password":"readonly","dbname":"analytics"}'

echo "==> Starting Redash"
$DC up -d
until curl -sf http://localhost:5000/ping >/dev/null; do sleep 2; done

API_KEY=$($DC exec -T redash-db psql -U postgres -tAc "select api_key from users where email='$ADMIN_EMAIL'")
DS_ID=$($DC exec -T redash-db psql -U postgres -tAc "select id from data_sources where name='analytics'")

create_query () {  # name, tags-json, sql
  curl -sf -X POST http://localhost:5000/api/queries \
    -H "Authorization: Key $API_KEY" -H "Content-Type: application/json" \
    -d "{\"name\":\"$1\",\"data_source_id\":$DS_ID,\"query\":\"$3\",\"tags\":$2,\"options\":{}}" >/dev/null
}

echo "==> Creating saved queries (only 'mcp'-tagged ones are visible to the assistant)"
create_query "Funnel by product type" '["mcp","funnel"]' \
  "SELECT product_type, status, COUNT(*) AS n FROM consultations GROUP BY 1, 2 ORDER BY 1, 3 DESC"
create_query "Weekly consultations by channel" '["mcp","kpi"]' \
  "SELECT date_trunc('week', created_at::timestamp) AS week, channel, COUNT(*) AS n FROM consultations GROUP BY 1, 2 ORDER BY 1 DESC, 3 DESC"
create_query "[internal] Customer contact export" '["ops"]' \
  "SELECT name, phone, email FROM customers"

cat <<EOF

Done. Redash: http://localhost:5000  ($ADMIN_EMAIL / $ADMIN_PASSWORD)

Add this to your MCP client config:
  REDASH_URL=http://localhost:5000
  REDASH_API_KEY=$API_KEY
  REDASH_DATA_SOURCE_ID=$DS_ID
EOF
