import time

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, PlainTextResponse

from app.config import settings
from app.crm_bridge import forward_lead_webhook, is_crm_bridge_configured, sync_lead_to_plusclouds_crm
from app.dns_check import normalize_host, verify_domain_dns
from app.schemas import (
    CachePurgeRequest,
    DomainCreateRequest,
    DomainUpdateRequest,
    PublishFromAgentRequest,
    PublishPageRequest,
    TrackingEventRequest,
)
from app.storage import store

app = FastAPI(
    title="PlusClouds AI Marketing Router (Component 2 & 3)",
    description="Multi-tenant CNAME, Caddy On-Demand TLS, Redis cache serving, and PlusClouds CRM lead tracking bridge",
    version="1.1.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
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
        raise HTTPException(status_code=401, detail="Invalid or missing ROUTER_API_KEY.")


# =====================================================================
# 1. CADDY ON-DEMAND TLS SECURITY GATE (Internal)
# =====================================================================
@app.get("/internal/tls/allow")
async def internal_tls_allow(domain: str = Query(..., description="Hostname Caddy requests a TLS certificate for")):
    """
    Caddy on_demand_tls.ask endpoint.
    200 OK -> Issue certificate.
    403 Forbidden -> Reject (prevents SSL DoS / rate-limit exhaustion).
    """
    allowed, reason = store.is_tls_allowed(domain)
    if not allowed:
        raise HTTPException(status_code=403, detail=f"TLS denied: {reason}")
    return PlainTextResponse(f"allowed:{reason}", status_code=200)


# =====================================================================
# 2. MANAGEMENT REST API (/api/v1)
# =====================================================================
@app.get("/api/v1/health")
async def health():
    return {
        "status": "ok",
        "service": "ai-marketing-router",
        "version": "1.1.0",
        "cname_target": settings.cname_target,
        "tls_require_verified": settings.tls_require_verified,
        "auth_enabled": bool(settings.router_api_key),
        "crm_bridge_configured": is_crm_bridge_configured(),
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
        raise HTTPException(status_code=404, detail="Domain not found.")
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
        raise HTTPException(status_code=404, detail="Domain not found.")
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
        raise HTTPException(status_code=404, detail="Domain not found.")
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
    Pull a generated landing page from Component 1 (ai-landing-page-agent)
    and publish it under the target custom domain + slug, refreshing Redis cache.
    """
    agent_base = (body.agent_url or settings.agent_api_url).rstrip("/")
    if not agent_base:
        raise HTTPException(status_code=400, detail="agent_url or AGENT_API_URL is not configured.")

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
                raise HTTPException(status_code=502, detail=f"Agent API error ({meta_r.status_code}): {meta_r.text[:200]}")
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
        raise HTTPException(status_code=502, detail=f"Failed to reach Component 1 Agent server: {exc}")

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
        raise HTTPException(status_code=404, detail="Published page not found.")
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
        "crm_bridge_configured": is_crm_bridge_configured(),
        "funnel": store.get_funnel_stats(),
    }


# =====================================================================
# 2b. TRACKING COLLECTOR & PLUSCLOUDS CRM PIPELINE BRIDGE (Component 3)
# =====================================================================
@app.post("/api/track")
@app.post("/api/v1/track")
async def track_event(ev: TrackingEventRequest, request: Request):
    """
    Receives pageview, CTA/WhatsApp click, and form_submit events from
    hosted landing pages, persists them locally, and syncs leads into
    the configured PlusClouds CRM / Flow pipeline stage.
    """
    host = normalize_host(request.headers.get("x-forwarded-host") or request.headers.get("host") or "")
    logged = store.log_event(host=host, ev=ev.model_dump())

    crm_result = {"synced": False, "crm_account_id": "", "crm_opportunity_id": "", "crm_flow_item_id": "", "error": ""}
    webhook_forwarded = False

    if ev.event_type == "form_submit":
        if is_crm_bridge_configured():
            crm_result = await sync_lead_to_plusclouds_crm(logged)
            store.update_event_crm_status(
                event_id=logged["id"],
                synced=bool(crm_result["synced"]),
                crm_account_id=crm_result["crm_account_id"],
                crm_opportunity_id=crm_result["crm_opportunity_id"],
                crm_flow_item_id=crm_result["crm_flow_item_id"],
                crm_error=crm_result["error"],
            )
        webhook_forwarded = await forward_lead_webhook(logged)

    return {
        "ok": True,
        "event_id": logged["id"],
        "crm_synced": bool(crm_result["synced"]),
        "crm_flow_item_id": crm_result["crm_flow_item_id"],
        "crm_error": crm_result["error"] if not crm_result["synced"] else "",
        "webhook_forwarded": webhook_forwarded,
    }


@app.get("/api/v1/funnel", dependencies=[Depends(verify_router_key)])
async def get_funnel(
    slug: str = Query(default=""),
    host: str = Query(default=""),
    campaign_tag: str = Query(default=""),
):
    return store.get_funnel_stats(slug=slug, host=host, campaign_tag=campaign_tag)


@app.post("/api/v1/funnel/retry-unsynced", dependencies=[Depends(verify_router_key)])
async def retry_unsynced_leads(limit: int = Query(default=50, ge=1, le=200)):
    """Retries syncing locally captured form_submit leads that failed or preceded CRM setup."""
    if not is_crm_bridge_configured():
        raise HTTPException(
            status_code=400,
            detail="PlusClouds CRM bridge is not configured (set PLUSCLOUDS_API_TOKEN, PLUSCLOUDS_FLOW_PIPELINE_ID, PLUSCLOUDS_FLOW_STAGE_ID).",
        )
    unsynced = store.list_unsynced_leads(limit=limit)
    synced_count = 0
    errors: list[dict[str, object]] = []
    for lead in unsynced:
        res = await sync_lead_to_plusclouds_crm(lead)
        store.update_event_crm_status(
            event_id=int(lead["id"]),
            synced=bool(res["synced"]),
            crm_account_id=res["crm_account_id"],
            crm_opportunity_id=res["crm_opportunity_id"],
            crm_flow_item_id=res["crm_flow_item_id"],
            crm_error=res["error"],
        )
        if res["synced"]:
            synced_count += 1
        else:
            errors.append({"event_id": lead["id"], "error": res["error"]})
    return {
        "attempted": len(unsynced),
        "synced": synced_count,
        "failed": len(errors),
        "errors": errors,
    }


# =====================================================================
# 3. MULTI-TENANT PUBLIC CACHE ROUTER (Host + Slug -> Redis HTML)
# =====================================================================
@app.get("/{slug:path}", response_class=HTMLResponse)
async def serve_tenant_page(slug: str, request: Request):
    """
    Serve pre-generated HTML directly from Redis cache based on the incoming
    Host header (e.g., go.customer.com) and path slug (e.g., startup-tr).
    """
    t0 = time.perf_counter()
    raw_host = request.headers.get("x-forwarded-host") or request.headers.get("host") or ""
    host = normalize_host(raw_host)

    html, resolved_slug, cache_hit = store.fetch_html_for_serving(host, slug)
    elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)

    if html is None:
        return HTMLResponse(
            content=(
                "<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'><title>Page Not Found</title></head>"
                "<body style='font-family:system-ui,sans-serif;display:flex;align-items:center;justify-content:center;min-height:100vh;background:#f8fafc;color:#334155;margin:0'>"
                f"<div style='text-align:center;padding:32px;background:#fff;border:1px solid #e2e8f0;border-radius:12px'>"
                f"<h1 style='margin:0 0 8px;font-size:20px;color:#0f172a'>Campaign Page Not Found</h1>"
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
