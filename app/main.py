import time

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, PlainTextResponse

from app.config import settings
from app.dns_check import normalize_host, verify_domain_dns
from app.schemas import (
    CachePurgeRequest,
    DomainCreateRequest,
    DomainUpdateRequest,
    PublishFromAgentRequest,
    PublishPageRequest,
)
from app.storage import store

app = FastAPI(
    title="PlusClouds AI Marketing Router (Component 2)",
    description="Multi-tenant CNAME + Caddy On-Demand TLS + Redis Cache Landing Page Serving Katmanı",
    version="1.0.0",
)


def verify_router_key(
    authorization: str | None = Header(default=None),
    x_api_key: str | None = Header(default=None),
):
    expected = (settings.router_api_key or "").strip()
    if not expected:
        return
    token = ""
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
    elif x_api_key:
        token = x_api_key.strip()
    if token != expected:
        raise HTTPException(status_code=401, detail="Geçersiz veya eksik ROUTER_API_KEY.")


# =====================================================================
# 1. CADDY ON-DEMAND TLS GÜVENLİK KAPISI (Internal)
# =====================================================================
@app.get("/internal/tls/allow")
async def internal_tls_allow(domain: str = Query(..., description="Caddy'nin SSL çıkaracağı Host adı")):
    """
    Caddy on_demand_tls.ask ucu.
    200 OK -> Sertifika çıkarılır.
    403 Forbidden -> Reddedilir (SSL DoS / rate-limit koruması).
    """
    allowed, reason = store.is_tls_allowed(domain)
    if not allowed:
        raise HTTPException(status_code=403, detail=f"TLS reddedildi: {reason}")
    return PlainTextResponse(f"allowed:{reason}", status_code=200)


# =====================================================================
# 2. YÖNETİM REST API (/api/v1)
# =====================================================================
@app.get("/api/v1/health")
async def health():
    return {
        "status": "ok",
        "service": "ai-marketing-router",
        "version": "1.0.0",
        "cname_target": settings.cname_target,
        "tls_require_verified": settings.tls_require_verified,
        "auth_enabled": bool(settings.router_api_key),
        "cache": store.cache.stats(),
    }


@app.post("/api/v1/domains", dependencies=[Depends(verify_router_key)])
async def create_domain(body: DomainCreateRequest):
    dns_result = None
    verified = False
    if body.verify_now:
        dns_result = verify_domain_dns(body.host)
        verified = dns_result.verified

    domain = store.upsert_domain(
        host=body.host,
        tenant_name=body.tenant_name,
        default_slug=body.default_slug,
        verified=verified,
    )
    return {
        "domain": domain,
        "dns_instructions": {
            "type": "CNAME",
            "host": domain["host"],
            "value": settings.cname_target,
        },
        "dns_check": dns_result.model_dump() if dns_result else None,
    }


@app.get("/api/v1/domains", dependencies=[Depends(verify_router_key)])
async def list_domains():
    return {"cname_target": settings.cname_target, "domains": store.list_domains()}


@app.get("/api/v1/domains/{host}", dependencies=[Depends(verify_router_key)])
async def get_domain(host: str):
    rec = store.get_domain(host)
    if not rec:
        raise HTTPException(status_code=404, detail="Domain bulunamadı.")
    return {"domain": rec, "pages": store.list_pages(host)}


@app.patch("/api/v1/domains/{host}", dependencies=[Depends(verify_router_key)])
async def update_domain(host: str, body: DomainUpdateRequest):
    updated = store.update_domain(
        host=host,
        tenant_name=body.tenant_name,
        default_slug=body.default_slug,
        active=body.active,
        verified=body.verified,
    )
    if not updated:
        raise HTTPException(status_code=404, detail="Domain bulunamadı.")
    return {"domain": updated}


@app.post("/api/v1/domains/{host}/verify", dependencies=[Depends(verify_router_key)])
async def verify_domain(host: str):
    rec = store.get_domain(host)
    if not rec:
        store.upsert_domain(host)
    result = verify_domain_dns(host)
    if result.verified:
        store.update_domain(host, verified=True)
    return {"dns_check": result.model_dump(), "domain": store.get_domain(host)}


@app.delete("/api/v1/domains/{host}", dependencies=[Depends(verify_router_key)])
async def delete_domain(host: str):
    if not store.delete_domain(host):
        raise HTTPException(status_code=404, detail="Domain bulunamadı.")
    return {"deleted": True, "host": normalize_host(host)}


@app.post("/api/v1/pages/publish", dependencies=[Depends(verify_router_key)])
async def publish_page(body: PublishPageRequest):
    result = store.publish_page(
        host=body.host,
        slug=body.slug,
        html=body.html,
        campaign_tag=body.campaign_tag,
        source_version=body.source_version,
        set_as_default=body.set_as_default,
    )
    return {
        "published": True,
        "public_url": f"https://{result['host']}/{result['slug']}",
        **result,
    }


@app.post("/api/v1/pages/publish-from-agent", dependencies=[Depends(verify_router_key)])
async def publish_from_agent(body: PublishFromAgentRequest):
    """
    Component 1 (ai-landing-page-agent) üzerinden üretilmiş sayfayı tek çağrıyla çekip
    hedef custom domain + slug altına yayınlar ve Redis cache'ini günceller.
    """
    agent_base = (body.agent_url or settings.agent_api_url).rstrip("/")
    if not agent_base:
        raise HTTPException(status_code=400, detail="agent_url veya AGENT_API_URL tanımlı değil.")

    headers = {}
    api_key = body.agent_api_key or settings.agent_api_key
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    meta_url = f"{agent_base}/api/v1/landing-pages/{body.agent_slug}"
    params = {}
    if body.agent_version:
        params["version"] = str(body.agent_version)

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            meta_r = await client.get(meta_url, headers=headers, params=params)
            if meta_r.status_code >= 400:
                raise HTTPException(status_code=502, detail=f"Agent API hatası ({meta_r.status_code}): {meta_r.text[:200]}")
            meta = meta_r.json()

            if body.portable:
                dl_r = await client.get(
                    f"{agent_base}/api/v1/landing-pages/{body.agent_slug}/download",
                    headers=headers,
                    params={**params, "portable": "true"},
                )
                html = dl_r.text if dl_r.status_code == 200 else meta["html"]
            else:
                html = meta["html"]
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Component 1 Agent sunucusuna bağlanılamadı: {exc}")

    target_slug = body.slug.strip() or body.agent_slug
    result = store.publish_page(
        host=body.host,
        slug=target_slug,
        html=html,
        campaign_tag=meta.get("campaign_tag", ""),
        source_version=int(meta.get("version", 1)),
        set_as_default=body.set_as_default,
    )
    return {
        "published": True,
        "pulled_from_agent": f"{agent_base} ({body.agent_slug} v{meta.get('version', 1)})",
        "public_url": f"https://{result['host']}/{result['slug']}",
        **result,
    }


@app.get("/api/v1/pages", dependencies=[Depends(verify_router_key)])
async def list_pages(host: str = Query(default="")):
    return {"pages": store.list_pages(host=host)}


@app.delete("/api/v1/pages/{host}/{slug}", dependencies=[Depends(verify_router_key)])
async def delete_page(host: str, slug: str):
    if not store.delete_page(host, slug):
        raise HTTPException(status_code=404, detail="Yayınlanmış sayfa bulunamadı.")
    return {"deleted": True, "host": normalize_host(host), "slug": slug}


@app.post("/api/v1/cache/purge", dependencies=[Depends(verify_router_key)])
async def purge_cache(body: CachePurgeRequest):
    return store.purge_cache(body.host, body.slug)


@app.get("/api/v1/stats", dependencies=[Depends(verify_router_key)])
async def stats():
    return {
        "cname_target": settings.cname_target,
        "cache": store.cache.stats(),
        "domains_count": len(store.list_domains()),
        "pages": store.list_pages(),
    }


# =====================================================================
# 3. MULTI-TENANT PUBLIC CACHE ROUTER (Host + Slug -> Redis HTML)
# =====================================================================
@app.get("/{slug:path}", response_class=HTMLResponse)
async def serve_tenant_page(slug: str, request: Request):
    """
    Gelen HTTP Host header'ı (örn. go.musteri.com) + path slug'ına (örn. startup-tr) göre
    hazır HTML'i doğrudan Redis cache'ten milisaniyede basar.
    """
    t0 = time.perf_counter()
    raw_host = request.headers.get("x-forwarded-host") or request.headers.get("host") or ""
    host = normalize_host(raw_host)

    html, resolved_slug, cache_hit = store.fetch_html_for_serving(host, slug)
    elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)

    if html is None:
        return HTMLResponse(
            content=(
                "<!DOCTYPE html><html lang='tr'><head><meta charset='utf-8'><title>Sayfa Bulunamadı</title></head>"
                "<body style='font-family:system-ui,sans-serif;display:flex;align-items:center;justify-content:center;min-height:100vh;background:#f8fafc;color:#334155;margin:0'>"
                f"<div style='text-align:center;padding:32px;background:#fff;border:1px solid #e2e8f0;border-radius:12px'>"
                f"<h1 style='margin:0 0 8px;font-size:20px;color:#0f172a'>Kampanya Sayfası Bulunamadı</h1>"
                f"<p style='margin:0;font-size:14px;color:#64748b'>Host: <code>{host or '-'}</code> &bull; Path: <code>/{slug}</code></p>"
                f"</div></body></html>"
            ),
            status_code=404,
            headers={
                "X-Cache": "MISS",
                "X-Tenant-Host": host,
                "X-Serve-Ms": str(elapsed_ms),
            },
        )

    return HTMLResponse(
        content=html,
        status_code=200,
        headers={
            "X-Cache": "HIT" if cache_hit else "MISS",
            "X-Cache-Backend": store.cache.backend_name,
            "X-Tenant-Host": host,
            "X-Tenant-Slug": resolved_slug,
            "X-Serve-Ms": str(elapsed_ms),
            "X-Powered-By": "PlusClouds-AI-Marketing-Router",
        },
    )
