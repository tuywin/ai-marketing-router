# API Dokümantasyonu — AI Marketing Router (Component 2)

**Canlı Base URL:** `https://ai-marketing.plusclouds.com`
**İnteraktif Swagger UI:** `https://ai-marketing.plusclouds.com/docs`
**ReDoc:** `https://ai-marketing.plusclouds.com/redoc`
**OpenAPI 3.1 Şeması (Postman / Insomnia / n8n import):** [`docs/openapi.json`](./openapi.json) veya `/openapi.json`

> **Önemli Not (Cloudflare WAF):** Eğer alan adı Cloudflare Proxy (turuncu bulut) arkasındaysa, dışarıdan içinde `<script>` geçen ham HTML `POST` istekleri WAF tarafından `403` ile engellenebilir. Üretim ortamında harici müşteri CNAME’lerinin doğrudan Caddy On-Demand TLS alabilmesi ve publish isteklerinin engellenmemesi için DNS kaydının **DNS-Only (gri bulut)** olması veya publish çağrılarının iç ağ/localhost (`http://127.0.0.1:8080`) üzerinden yapılması önerilir.

---

## Kimlik Doğrulama (Authentication)
`.env` içinde `ROUTER_API_KEY` tanımlıysa tüm yönetim uçları (`/api/v1/*`, hariç: `/api/v1/health`) yetkilendirme ister:

```http
Authorization: Bearer <ROUTER_API_KEY>
```
Alternatif başlık:
```http
X-API-Key: <ROUTER_API_KEY>
```

---

## Uç Nokta Özeti

| Metot | Uç | Auth | Açıklama |
|---|---|---|---|
| `GET` | `/api/v1/health` | Hayır | Servis durumu, `cname_target` ve Redis cache backend bilgisi |
| `GET` | `/internal/tls/allow?domain=...` | Hayır *(internal)* | Caddy On-Demand TLS güvenlik kapısı (`200` izin / `403` ret) |
| `POST` | `/api/v1/domains` | Evet | Yeni müşteri custom domain’i (CNAME) kaydeder |
| `GET` | `/api/v1/domains` | Evet | Tüm kayıtlı domain’leri, doğrulama durumlarını ve hit sayılarını listeler |
| `GET` | `/api/v1/domains/{host}` | Evet | Tek domain detayı ve altında yayınlanmış sayfalar |
| `PATCH` | `/api/v1/domains/{host}` | Evet | `tenant_name`, `default_slug`, `active`, `verified` günceller |
| `POST` | `/api/v1/domains/{host}/verify` | Evet | Canlı DNS CNAME / A kaydı doğrulaması çalıştırır |
| `DELETE` | `/api/v1/domains/{host}` | Evet | Domain’i, tüm sayfalarını ve Redis cache kayıtlarını siler |
| `POST` | `/api/v1/pages/publish` | Evet | Ham HTML’i `(host, slug)` altına yayınlar ve Redis’i günceller |
| `POST` | `/api/v1/pages/publish-from-agent` | Evet | Component 1 (`ai-landing-page-agent`)’tan çekip yayınlar |
| `GET` | `/api/v1/pages?host=...` | Evet | Yayınlanmış tüm sayfaları (isteğe bağlı host filtreli) listeler |
| `DELETE` | `/api/v1/pages/{host}/{slug}` | Evet | Sayfayı siler ve Redis key’ini temizler |
| `POST` | `/api/v1/cache/purge` | Evet | Tekil `(host, slug)` veya tüm `host/*` Redis cache temizliği |
| `GET` | `/api/v1/stats` | Evet | Redis hit/miss, domain sayısı ve yayın istatistikleri |
| `GET` | `/{slug}` | Hayır | Gelen `Host` header’ına göre Redis’ten canlı HTML sunar |

---

## Detaylı Uç Örnekleri

### 1. Müşteri Domain’i Ekle — `POST /api/v1/domains`
```bash
curl -X POST "https://ai-marketing.plusclouds.com/api/v1/domains" \
  -H "Authorization: Bearer $ROUTER_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "host": "go.musteri.com",
    "tenant_name": "Müşteri A.Ş.",
    "default_slug": "startup-tr",
    "verify_now": false
  }'
```
**Yanıt (`200 OK`):**
```json
{
  "domain": {
    "host": "go.musteri.com",
    "tenant_name": "Müşteri A.Ş.",
    "default_slug": "startup-tr",
    "verified": false,
    "active": true
  },
  "dns_instructions": {
    "type": "CNAME",
    "host": "go.musteri.com",
    "value": "ai-marketing.plusclouds.com"
  },
  "dns_check": null
}
```

### 2. DNS CNAME Doğrula — `POST /api/v1/domains/{host}/verify`
```bash
curl -X POST "https://ai-marketing.plusclouds.com/api/v1/domains/go.musteri.com/verify" \
  -H "Authorization: Bearer $ROUTER_API_KEY"
```
CNAME (veya A kaydı IP eşleşmesi) tutarsa `verified: true` yapılır ve Caddy On-Demand TLS o domain için otomatik HTTPS sertifikası çıkarmaya başlar.

### 3. Caddy On-Demand TLS Güvenlik Kapısı — `GET /internal/tls/allow`
Caddy, yeni bir `Host` için Let’s Encrypt sertifikası almadan önce bu uca sorar:
* Kayıtsız veya doğrulanmamış domain → `403 Forbidden`
* `CNAME_TARGET` veya doğrulanmış aktif domain → `200 OK` (`allowed:allowed`)

### 4. Ham HTML Yayınla — `POST /api/v1/pages/publish`
```json
{
  "host": "go.musteri.com",
  "slug": "startup-tr",
  "html": "<!DOCTYPE html>...",
  "campaign_tag": "startup_tr_pilot",
  "source_version": 1,
  "set_as_default": true
}
```
Redis key’i (`lp:go.musteri.com:startup-tr`) anında güncellenir (invalidate + warm).

### 5. Component 1 Agent’tan Çekip Yayınla — `POST /api/v1/pages/publish-from-agent`
```json
{
  "host": "go.musteri.com",
  "slug": "startup-tr",
  "agent_slug": "eaglet-leadocean-glm53",
  "agent_url": "http://127.0.0.1:8000",
  "agent_api_key": "",
  "portable": true,
  "set_as_default": true
}
```

### 6. Tekil Cache Temizleme — `POST /api/v1/cache/purge`
```json
{
  "host": "go.musteri.com",
  "slug": "startup-tr"
}
```
*(Tüm domain’deki sayfaları temizlemek için `slug` boş bırakılır.)*

---

## Canlı Sunum Yanıt Başlıkları (`GET /{slug}`)
Ziyaretçi `https://go.musteri.com/startup-tr` (veya `default_slug` tanımlıysa `/`) açtığında dönen başlıca header’lar:

```http
HTTP/2 200
x-cache: HIT
x-cache-backend: redis
x-tenant-host: go.musteri.com
x-tenant-slug: startup-tr
x-serve-ms: 4.54
x-powered-by: PlusClouds-AI-Marketing-Router
via: 1.1 Caddy
```

---

## Hata Kodları
| Kod | Anlamı |
|---|---|
| `400` | Eksik/geçersiz parametre (örn. `agent_url` boş) |
| `401` | Geçersiz veya eksik `ROUTER_API_KEY` |
| `403` | `/internal/tls/allow` — domain kayıtlı değil, pasif veya DNS’i doğrulanmamış |
| `404` | Domain veya yayınlanmış kampanya sayfası bulunamadı |
| `502` | `publish-from-agent` sırasında Component 1 Agent sunucusuna ulaşılamadı |
