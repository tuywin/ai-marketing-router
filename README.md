# AI Marketing Router (Component 2 — CNAME + Caddy SSL + Redis Cache)

Multi-tenant custom domain (**CNAME**), otomatik HTTPS (**Caddy On-Demand TLS + `ask` güvenlik kapısı**) ve yüksek hızlı **Redis HTML Cache** sunum katmanı.

**Component 1** ([ai-landing-page-agent](https://github.com/tuywin/ai-landing-page-agent)) ile üretilen landing page’leri tek API/CLI çağrısıyla `https://go.musteri.com/kampanya` adresinde milisaniyede yayına alır.

---

## Mimari Akış
```text
Ziyaretçi (https://go.musteri.com/startup-tr)
   │
   ▼
Caddy (80/443 — On-Demand TLS)
   ├── İlk HTTPS isteğinde sorar: GET /internal/tls/allow?domain=go.musteri.com
   │     ├── DB'de kayıtlı + DNS doğrulanmış -> 200 OK (Let's Encrypt SSL çıkarır)
   │     └── Bilinmeyen / onaysız domain     -> 403 Forbidden (SSL DoS koruması)
   ▼
Router API (FastAPI :8080)
   ├── Host + Slug eşleştirir -> Redis key: lp:go.musteri.com:startup-tr
   ├── Redis HIT  -> Hazır HTML ~1–5 ms'de basılır (X-Cache: HIT)
   └── Redis MISS -> SQLite'tan okuyup Redis'e yazar ve basar (X-Cache: MISS)
```

---

## PlusClouds Ubuntu Sunucusunda 5 Adımda Canlı Kurulum

1. **PlusClouds panelden 1 küçük Ubuntu 24.04 sunucusu aç** (1–2 vCPU, 2 GB RAM fazlasıyla yeter) ve güvenlik duvarında **80** ve **443** portlarını aç.
2. **DNS A kaydını bağla:**
   * `ai-marketing.plusclouds.com` → `<SUNUCU_PUBLIC_IP>`
3. **Sunucuya SSH ile bağlanıp Docker kur:**
   ```bash
   curl -fsSL https://get.docker.com | sh
   ```
4. **Projeyi çek, `.env` dosyasını ayarla ve tek komutla ayağa kaldır:**
   ```bash
   git clone https://github.com/tuywin/ai-marketing-router.git
   cd ai-marketing-router
   cp .env.example .env
   nano .env   # ROUTER_API_KEY, CNAME_TARGET, ACME_EMAIL değerlerini düzenle

   docker compose up -d --build
   ```
5. **Sağlık ve Redis kontrolü:**
   ```bash
   curl -s http://127.0.0.1:8080/api/v1/health
   ```
   Çıktıda `"cache": {"backend": "redis", ...}` görünüyorsa **Caddy + FastAPI + Redis** canlıdır!

---

## Kullanım (CLI ve HTTP REST)

### 1. Müşteri Domain’i (CNAME) Kaydetme & DNS Doğrulama
```bash
# Domain ekle (müşteriye verilecek CNAME talimatını döner)
./router-ctl domain add go.musteri.com --tenant "Müşteri A.Ş." --default-slug startup-tr --api-key "$ROUTER_API_KEY"

# Müşteri DNS'inde CNAME (go.musteri.com -> ai-marketing.plusclouds.com) ekledikten sonra doğrula:
./router-ctl domain verify go.musteri.com --api-key "$ROUTER_API_KEY"

# Caddy On-Demand TLS kapısının izin verdiğini teyit et:
./router-ctl tls-check go.musteri.com
```

### 2. Component 1 (`ai-landing-page-agent`)’tan Çekip Yayınlama
```bash
./router-ctl publish-from-agent \
  --host go.musteri.com \
  --slug startup-tr \
  --agent-slug eaglet-leadocean-glm53 \
  --agent-url http://127.0.0.1:8000 \
  --default \
  --api-key "$ROUTER_API_KEY"
```

### 3. Doğrudan HTML Dosyası Yayınlama & Tekil Cache Temizleme (Purge)
```bash
# HTML yayınla (Redis cache otomatik güncellenir)
./router-ctl publish --host go.musteri.com --slug startup-tr --html-file ./page.html --default --api-key "$ROUTER_API_KEY"

# Sadece o sayfanın Redis cache'ini temizle
./router-ctl purge --host go.musteri.com --slug startup-tr --api-key "$ROUTER_API_KEY"
```

### Temel REST API Uçları
| Metot | Uç | Açıklama |
|---|---|---|
| `GET` | `/api/v1/health` | Sağlık ve Redis cache durumu |
| `GET` | `/internal/tls/allow?domain=...` | Caddy On-Demand TLS güvenlik kapısı (`200` / `403`) |
| `POST` | `/api/v1/domains` | Müşteri domain’i ekle + CNAME talimatı al |
| `POST` | `/api/v1/domains/{host}/verify` | Canlı DNS CNAME / A kaydı doğrula |
| `POST` | `/api/v1/pages/publish` | Ham HTML’i `(host, slug)` altına yayınla ve cache’le |
| `POST` | `/api/v1/pages/publish-from-agent` | Component 1 Agent’tan çekip yayınla |
| `POST` | `/api/v1/cache/purge` | Tekil `(host, slug)` veya tüm `host/*` cache temizliği |
| `GET` | `/api/v1/stats` | Domain, yayın ve cache hit istatistikleri |
| `GET` | `/{slug}` | Gelen `Host` header’ına göre Redis cache’ten HTML sunar |

---

### Tam API Dokümantasyonu
* **Markdown Referans:** [`docs/API.md`](./docs/API.md)
* **OpenAPI 3.1 JSON (Postman / n8n import):** [`docs/openapi.json`](./docs/openapi.json)
* **Canlı Swagger UI:** `https://ai-marketing.plusclouds.com/docs`
* **Canlı ReDoc:** `https://ai-marketing.plusclouds.com/redoc`

---

## Lokal Test (Docker Olmadan)
```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8080

# Başka terminalde otomatik smoke test:
./scripts/smoke-test.sh
```
*(Lokal modda Redis çalışmıyorsa otomatik bellek içi fallback devreye girer; Docker Compose içinde gerçek Redis 7 Alpine kullanılır.)*
