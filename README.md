# AI Marketing Router

**Multi-tenant edge serving layer for custom domains (CNAME), automatic HTTPS (Caddy On-Demand TLS), and Redis-backed HTML caching.**

Part of the **PlusClouds AI Dynamic Marketing** architecture — developed in collaboration with **[PlusClouds](https://plusclouds.com)** to let marketing teams and SaaS customers launch campaign landing pages on their own domains (`https://go.customer.com/campaign`) in seconds, without touching or rebuilding their primary website.

---

## Project Context & Why We Built This

In most organizations, marketing and growth teams have near-zero direct access to the main corporate website. Launching or iterating on a single campaign landing page often means waiting days for web developers and release cycles — killing experimentation speed.

Working alongside **[PlusClouds](https://plusclouds.com)** on the **Eaglet & LeadOcean** growth ecosystem (initiated with Founder & CEO **Harun Barış Bulut**), we designed a two-component architecture to eliminate that bottleneck completely:

1. **Component 1 — [ai-landing-page-agent](https://github.com/tuywin/ai-landing-page-agent):** Generates brand-matched, single-file responsive landing pages via CLI or HTTP REST using **PlusClouds Neo Cloud & AI** (`plusclouds/glm-5.3-flash`) and Google Gemini, with automatic UTM/tag/pixel tracking injection.
2. **Component 2 — `ai-marketing-router` *(this repository)*:** Hosts those generated pages across unlimited customer CNAME domains behind **Caddy On-Demand TLS** and **Redis 7**, serving cached HTML in milliseconds with zero runtime LLM overhead.

Live deployment (running on **PlusClouds Compute Cloud**):
* **Live Landing Page Demo:** https://ai-marketing.plusclouds.com/startup-tr
* **Interactive Swagger UI:** https://ai-marketing.plusclouds.com/docs
* **ReDoc:** https://ai-marketing.plusclouds.com/redoc

---

## Architecture

```text
Visitor (https://go.customer.com/startup-tr)
   │
   ▼
Caddy (Ports 80 / 443 — On-Demand TLS)
   ├── First HTTPS handshake checks: GET /internal/tls/allow?domain=go.customer.com
   │     ├── Registered + DNS-verified domain -> 200 OK (auto-issues Let's Encrypt cert)
   │     └── Unknown / unverified domain      -> 403 Forbidden (prevents SSL DoS)
   ▼
Router API (FastAPI :8080)
   ├── Resolves Host + Slug -> Redis key: lp:go.customer.com:startup-tr
   ├── Redis HIT  -> Returns cached HTML in ~1–5 ms (X-Cache: HIT)
   └── Redis MISS -> Loads from SQLite, warms Redis, serves HTML (X-Cache: MISS)
```

---

## Quick Deployment (Docker Compose)

1. Provision a small Linux VM (e.g., Ubuntu 24.04, 1–2 vCPU, 2 GB RAM) on **PlusClouds Compute Cloud** with ports **80** and **443** open.
2. Point your target DNS `A` record to the server IP (e.g., `ai-marketing.plusclouds.com -> <SERVER_IP>`). For external customer CNAMEs with Caddy On-Demand TLS, keep the record **DNS-Only** (unproxied) or use Cloudflare for SaaS.
3. Install Docker and launch the stack:
   ```bash
   curl -fsSL https://get.docker.com | sh
   git clone https://github.com/tuywin/ai-marketing-router.git
   cd ai-marketing-router
   cp .env.example .env
   # Edit .env and set ROUTER_API_KEY, CNAME_TARGET, and ACME_EMAIL
   docker compose up -d --build
   ```
4. Verify health and Redis connectivity:
   ```bash
   curl -s http://127.0.0.1:8080/api/v1/health
   ```
   Confirm `"cache": {"backend": "redis", ...}` in the response.

---

## CLI & HTTP REST Usage

### 1. Register and Verify a Customer Domain (CNAME)
```bash
# Add domain (returns the exact CNAME record to give the customer)
./router-ctl domain add go.customer.com --tenant "Acme Corp" --default-slug startup-tr --api-key "$ROUTER_API_KEY"

# Verify live DNS CNAME (go.customer.com -> ai-marketing.plusclouds.com)
./router-ctl domain verify go.customer.com --api-key "$ROUTER_API_KEY"

# Check the Caddy On-Demand TLS gate
./router-ctl tls-check go.customer.com
```

### 2. Pull & Publish Directly from Component 1 (`ai-landing-page-agent`)
```bash
./router-ctl publish-from-agent \
  --host go.customer.com \
  --slug startup-tr \
  --agent-slug eaglet-leadocean-glm53 \
  --agent-url http://127.0.0.1:8000 \
  --default \
  --api-key "$ROUTER_API_KEY"
```

### 3. Publish Raw HTML or Purge Cache
```bash
# Publish standalone HTML (automatically warms/updates Redis cache)
./router-ctl publish --host go.customer.com --slug startup-tr --html-file ./page.html --default --api-key "$ROUTER_API_KEY"

# Purge a single (host, slug) cache entry (omit --slug to purge the entire domain)
./router-ctl purge --host go.customer.com --slug startup-tr --api-key "$ROUTER_API_KEY"
```

### API Documentation
* **Full Markdown Reference:** [`docs/API.md`](./docs/API.md)
* **OpenAPI 3.1 Spec (Postman / Insomnia / n8n):** [`docs/openapi.json`](./docs/openapi.json)
* **Live Swagger UI:** https://ai-marketing.plusclouds.com/docs
* **Live ReDoc:** https://ai-marketing.plusclouds.com/redoc

---

## Local Development (Without Docker)

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8080

# Run the automated end-to-end smoke test in another terminal:
./scripts/smoke-test.sh
```
*(When Redis is unavailable locally, the cache layer falls back gracefully to an in-memory store. In Docker Compose, Redis 7 Alpine is used.)*

---

## CI/CD & Docker Registry (GitHub Actions)

[`.github/workflows/docker-publish.yml`](./.github/workflows/docker-publish.yml) runs automatically on pushes to `main`, `v*` tags, pull requests targeting `main`, and manual `workflow_dispatch`:

1. **`test`** — Installs dependencies on Python 3.13, runs `py_compile`, executes the isolated `unittest` suite (`python -m unittest discover -s tests -v`), and verifies `app.cli --help`.
2. **`docker`** — Builds the `linux/amd64` Docker image with Buildx, starts the container in a live smoke test (`/api/v1/health` and `/openapi.json`), and conditionally pushes the tagged image to your Docker registry.

### Required GitHub Repository Secrets

Configure these under **Settings → Secrets and variables → Actions**:

| Secret | Required to Push | Description |
| :--- | :--- | :--- |
| `REGISTRY_URL` | Yes | Registry hostname (e.g., `registry.plusclouds.com`) |
| `REGISTRY_USERNAME` | Yes | Registry username or service account |
| `REGISTRY_PASSWORD` | Yes | Registry password or access token |
| `REGISTRY_NAMESPACE` | No | Optional registry namespace/project (defaults to lowercase repository owner) |

* **Safe fallback:** When registry secrets are not configured (or on pull requests), the workflow still runs unit tests, builds the Docker image, and verifies the container smoke test, cleanly skipping the push step.
* **Published image tags:** `main`, `latest` (on the default branch), `sha-<commit>`, and semantic version tags on `v*` releases.

---

## About the Author

Built by **Emir Yıldız** ([@tuywin](https://github.com/tuywin)) as part of a hands-on engineering collaboration with **[PlusClouds](https://plusclouds.com)** focused on AI-driven growth automation, **Eaglet**, and **LeadOcean**.
