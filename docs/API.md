# API Documentation — AI Marketing Router (Component 2)

**Live Base URL:** `https://ai-marketing.plusclouds.com`
**Interactive Swagger UI:** `https://ai-marketing.plusclouds.com/docs`
**ReDoc:** `https://ai-marketing.plusclouds.com/redoc`
**OpenAPI 3.1 Spec (Postman / Insomnia / n8n):** [`docs/openapi.json`](./openapi.json) or `/openapi.json`

> **Cloudflare WAF Note:** If the domain sits behind an orange-cloud Cloudflare proxy, external `POST` requests containing raw HTML (`<script>`) may be blocked with `403` by Cloudflare WAF. For production multi-tenant CNAMEs and direct Caddy On-Demand TLS issuance, configure the `CNAME_TARGET` DNS record as **DNS-Only (grey cloud)**, or route publish calls over the internal network (`http://127.0.0.1:8080`).

---

## Authentication

When `ROUTER_API_KEY` is set in `.env`, all management endpoints under `/api/v1/*` (except `/api/v1/health`) require:

```http
Authorization: Bearer <ROUTER_API_KEY>
```
Alternative header:
```http
X-API-Key: <ROUTER_API_KEY>
```
When `ROUTER_API_KEY` is empty, authentication is disabled for local development.

---

## Endpoint Summary

| Method | Endpoint | Auth | Description |
|---|---|---|---|
| `GET` | `/api/v1/health` | No | Service health, `cname_target`, and Redis cache backend status |
| `GET` | `/internal/tls/allow?domain=...` | No *(internal)* | Caddy On-Demand TLS security gate (`200` allow / `403` deny) |
| `POST` | `/api/v1/domains` | Yes | Register a customer custom domain (CNAME) |
| `GET` | `/api/v1/domains` | Yes | List registered domains, verification status, and hit counts |
| `GET` | `/api/v1/domains/{host}` | Yes | Get domain details and all published pages under that host |
| `PATCH` | `/api/v1/domains/{host}` | Yes | Update `tenant_name`, `default_slug`, `active`, or `verified` |
| `POST` | `/api/v1/domains/{host}/verify` | Yes | Run live DNS CNAME / A-record verification against `CNAME_TARGET` |
| `DELETE` | `/api/v1/domains/{host}` | Yes | Delete a domain, its pages, and purge its Redis cache entries |
| `POST` | `/api/v1/pages/publish` | Yes | Publish raw HTML under `(host, slug)` and update Redis cache |
| `POST` | `/api/v1/pages/publish-from-agent` | Yes | Pull a generated page from Component 1 (`ai-landing-page-agent`) and publish |
| `GET` | `/api/v1/pages?host=...` | Yes | List published pages (optionally filtered by host) |
| `DELETE` | `/api/v1/pages/{host}/{slug}` | Yes | Delete a published page and purge its Redis cache key |
| `POST` | `/api/v1/cache/purge` | Yes | Purge a single `(host, slug)` or all `host/*` Redis cache keys |
| `GET` | `/api/v1/stats` | Yes | Redis hit/miss stats, domain count, page metrics, and funnel summary |
| `POST` | `/api/track` (or `/api/v1/track`) | No | Record pageview, CTA/WhatsApp click, or lead form submission and sync leads to PlusClouds CRM / Flow pipeline |
| `GET` | `/api/v1/funnel` | Yes | Retrieve funnel counts (`pageviews`, `cta_clicks`, `whatsapp_clicks`, `form_submits`, `crm_synced_leads`) and captured leads |
| `POST` | `/api/v1/funnel/retry-unsynced` | Yes | Retry syncing locally stored leads that were not yet synced to PlusClouds CRM |
| `GET` | `/{slug}` | No | Serve cached HTML by matching `Host` header and path slug |

---

## Endpoint Examples

### 1. Register a Custom Domain — `POST /api/v1/domains`
```bash
curl -X POST "https://ai-marketing.plusclouds.com/api/v1/domains" \
  -H "Authorization: Bearer $ROUTER_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "host": "go.customer.com",
    "tenant_name": "Acme Corp",
    "default_slug": "startup-tr",
    "verify_now": false
  }'
```
**Response (`200 OK`):**
```json
{
  "domain": {
    "host": "go.customer.com",
    "tenant_name": "Acme Corp",
    "default_slug": "startup-tr",
    "verified": false,
    "active": true
  },
  "dns_instructions": {
    "type": "CNAME",
    "host": "go.customer.com",
    "value": "ai-marketing.plusclouds.com"
  },
  "dns_check": null
}
```

### 2. Verify DNS CNAME — `POST /api/v1/domains/{host}/verify`
```bash
curl -X POST "https://ai-marketing.plusclouds.com/api/v1/domains/go.customer.com/verify" \
  -H "Authorization: Bearer $ROUTER_API_KEY"
```
When the CNAME (or resolved A record) matches `CNAME_TARGET`, `verified` is set to `true` and Caddy is permitted to issue a TLS certificate on the next HTTPS request.

### 3. Caddy On-Demand TLS Gate — `GET /internal/tls/allow`
Called internally by Caddy before requesting a Let's Encrypt certificate:
* Unregistered, inactive, or unverified domain → `403 Forbidden`
* `CNAME_TARGET` or verified active domain → `200 OK` (`allowed:allowed`)

### 4. Publish Raw HTML — `POST /api/v1/pages/publish`
```json
{
  "host": "go.customer.com",
  "slug": "startup-tr",
  "html": "<!DOCTYPE html>...",
  "campaign_tag": "startup_tr_pilot",
  "source_version": 1,
  "set_as_default": true
}
```
Immediately invalidates and warms the Redis key `lp:go.customer.com:startup-tr`.

### 5. Publish Directly from Component 1 — `POST /api/v1/pages/publish-from-agent`
```json
{
  "host": "go.customer.com",
  "slug": "startup-tr",
  "agent_slug": "eaglet-leadocean-glm53",
  "agent_url": "http://127.0.0.1:8000",
  "agent_api_key": "",
  "portable": true,
  "set_as_default": true
}
```

### 6. Purge Cache — `POST /api/v1/cache/purge`
```json
{
  "host": "go.customer.com",
  "slug": "startup-tr"
}
```
*(Omit or leave `slug` empty to purge all cached pages under `host`.)*

---

## Public Serving Response Headers (`GET /{slug}`)
```http
HTTP/2 200
x-cache: HIT
x-cache-backend: redis
x-tenant-host: go.customer.com
x-tenant-slug: startup-tr
x-serve-ms: 4.54
x-powered-by: PlusClouds-AI-Marketing-Router
via: 1.1 Caddy
```

---

## Error Codes
| Status | Meaning |
|---|---|
| `400` | Missing or invalid parameter (e.g., `agent_url` not configured) |
| `401` | Missing or invalid `ROUTER_API_KEY` |
| `403` | `/internal/tls/allow` — domain is unregistered, inactive, or unverified |
| `404` | Domain or published landing page not found |
| `502` | Failed to reach Component 1 (`ai-landing-page-agent`) during `publish-from-agent` |
