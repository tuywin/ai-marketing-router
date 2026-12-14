#!/usr/bin/env bash
# Component 2 (ai-marketing-router) Uçtan Uca Smoke Testi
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
echo "=== 2. Müşteri Domain Ekle (go.ornekstartup.com) ==="
curl -sS -X POST "${ROUTER_URL}/api/v1/domains" \
  -H "Content-Type: application/json" "${AUTH_HEADER[@]}" \
  -d '{"host":"go.ornekstartup.com","tenant_name":"Örnek Startup","default_slug":"startup-tr"}' | python3 -m json.tool

echo ""
echo "=== 3. Caddy TLS Güvenlik Kapısı Testi ==="
echo -n "Kayıtsız saldırgan domain (evil.example.com) -> HTTP "
curl -sS -o /dev/null -w "%{http_code}\n" "${ROUTER_URL}/internal/tls/allow?domain=evil.example.com"
echo -n "Doğrulanmamış müşteri domain (go.ornekstartup.com) -> HTTP "
curl -sS -o /dev/null -w "%{http_code}\n" "${ROUTER_URL}/internal/tls/allow?domain=go.ornekstartup.com"

echo ""
echo "=== 4. Admin Onayı (Test İçin verified=true) + TLS Tekrar Test ==="
curl -sS -X PATCH "${ROUTER_URL}/api/v1/domains/go.ornekstartup.com" \
  -H "Content-Type: application/json" "${AUTH_HEADER[@]}" \
  -d '{"verified":true}' > /dev/null
echo -n "Doğrulanmış domain (go.ornekstartup.com) -> HTTP "
curl -sS -o /dev/null -w "%{http_code}\n" "${ROUTER_URL}/internal/tls/allow?domain=go.ornekstartup.com"

echo ""
echo "=== 5. HTML Yayınla + Multi-Tenant Host Header ile Cache Testi ==="
curl -sS -X POST "${ROUTER_URL}/api/v1/pages/publish" \
  -H "Content-Type: application/json" "${AUTH_HEADER[@]}" \
  -d '{"host":"go.ornekstartup.com","slug":"startup-tr","campaign_tag":"startup_tr_pilot","set_as_default":true,"html":"<!DOCTYPE html><html><body><h1>Merhaba PlusClouds Multi-Tenant Cache!</h1></body></html>"}' | python3 -m json.tool

echo ""
echo "--- İstek 1 (Cache'ten HIT beklenir - publish anında warm edilir) ---"
curl -sS -D - -o /dev/null -H "Host: go.ornekstartup.com" "${ROUTER_URL}/startup-tr" | grep -iE '^(HTTP/|x-cache|x-tenant|x-serve)'

echo "--- Cache Purge (Tekil Invalidation) ---"
curl -sS -X POST "${ROUTER_URL}/api/v1/cache/purge" \
  -H "Content-Type: application/json" "${AUTH_HEADER[@]}" \
  -d '{"host":"go.ornekstartup.com","slug":"startup-tr"}' | python3 -m json.tool

echo "--- Purge Sonrası İstek 2 (MISS -> DB'den okuyup cache'e yazar) ---"
curl -sS -D - -o /dev/null -H "Host: go.ornekstartup.com" "${ROUTER_URL}/startup-tr" | grep -iE '^(HTTP/|x-cache|x-tenant|x-serve)'

echo "--- İstek 3 (Tekrar HIT) ---"
curl -sS -D - -o /dev/null -H "Host: go.ornekstartup.com" "${ROUTER_URL}/startup-tr" | grep -iE '^(HTTP/|x-cache|x-tenant|x-serve)'

echo "--- Ana Dizin (/) Default Slug Testi ---"
curl -sS -D - -o /dev/null -H "Host: go.ornekstartup.com" "${ROUTER_URL}/" | grep -iE '^(HTTP/|x-cache|x-tenant|x-serve)'
