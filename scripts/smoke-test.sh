#!/usr/bin/env bash
# End-to-end smoke test for Component 2 (ai-marketing-router)
set -euo pipefail

ROUTER_URL="${ROUTER_URL:-http://127.0.0.1:8080}"
API_KEY="${ROUTER_API_KEY:-}"
AUTH_HEADER=()
if [ -n "${API_KEY}" ]; then
  AUTH_HEADER=(-H "Authorization: Bearer ${API_KEY}")
fi

echo "=== 1. Health Check ==="
curl -sS "${ROUTER_URL}/api/v1/health" | python3 -m json.tool

echo ""
echo "=== 2. Register Customer Domain (go.example-startup.com) ==="
curl -sS -X POST "${ROUTER_URL}/api/v1/domains" \
  -H "Content-Type: application/json" "${AUTH_HEADER[@]}" \
  -d '{"host":"go.example-startup.com","tenant_name":"Example Startup","default_slug":"startup-tr"}' | python3 -m json.tool

echo ""
echo "=== 3. Caddy TLS Security Gate Test ==="
echo -n "Unregistered domain (evil.example.com) -> HTTP "
curl -sS -o /dev/null -w "%{http_code}\n" "${ROUTER_URL}/internal/tls/allow?domain=evil.example.com"
echo -n "Unverified domain (go.example-startup.com) -> HTTP "
curl -sS -o /dev/null -w "%{http_code}\n" "${ROUTER_URL}/internal/tls/allow?domain=go.example-startup.com"

echo ""
echo "=== 4. Admin Override (verified=true) + TLS Re-check ==="
curl -sS -X PATCH "${ROUTER_URL}/api/v1/domains/go.example-startup.com" \
  -H "Content-Type: application/json" "${AUTH_HEADER[@]}" \
  -d '{"verified":true}' > /dev/null
echo -n "Verified domain (go.example-startup.com) -> HTTP "
curl -sS -o /dev/null -w "%{http_code}\n" "${ROUTER_URL}/internal/tls/allow?domain=go.example-startup.com"

echo ""
echo "=== 5. Publish HTML + Multi-Tenant Host Header Cache Test ==="
curl -sS -X POST "${ROUTER_URL}/api/v1/pages/publish" \
  -H "Content-Type: application/json" "${AUTH_HEADER[@]}" \
  -d '{"host":"go.example-startup.com","slug":"startup-tr","campaign_tag":"startup_tr_pilot","set_as_default":true,"html":"<!DOCTYPE html><html><body><h1>Hello from PlusClouds Multi-Tenant Cache!</h1></body></html>"}' | python3 -m json.tool

echo ""
echo "--- Request 1 (expect HIT - cache is warmed on publish) ---"
curl -sS -D - -o /dev/null -H "Host: go.example-startup.com" "${ROUTER_URL}/startup-tr" | grep -iE '^(HTTP/|x-cache|x-tenant|x-serve)'

echo "--- Single-Key Cache Purge ---"
curl -sS -X POST "${ROUTER_URL}/api/v1/cache/purge" \
  -H "Content-Type: application/json" "${AUTH_HEADER[@]}" \
  -d '{"host":"go.example-startup.com","slug":"startup-tr"}' | python3 -m json.tool

echo "--- Request 2 after purge (expect MISS -> re-warms Redis) ---"
curl -sS -D - -o /dev/null -H "Host: go.example-startup.com" "${ROUTER_URL}/startup-tr" | grep -iE '^(HTTP/|x-cache|x-tenant|x-serve)'

echo "--- Request 3 (expect HIT again) ---"
curl -sS -D - -o /dev/null -H "Host: go.example-startup.com" "${ROUTER_URL}/startup-tr" | grep -iE '^(HTTP/|x-cache|x-tenant|x-serve)'

echo "--- Root (/) Default Slug Test ---"
curl -sS -D - -o /dev/null -H "Host: go.example-startup.com" "${ROUTER_URL}/" | grep -iE '^(HTTP/|x-cache|x-tenant|x-serve)'
