"""
Component 3 bridge: syncs captured landing page leads (form_submit events)
into PlusClouds CRM / Flow pipelines (https://apiv4.plusclouds.com):
  1. POST /crm/accounts (unless PLUSCLOUDS_CRM_ACCOUNT_ID is pre-configured)
  2. POST /crm/opportunities (linked to crm_account_id)
  3. POST /flow/items (places the opportunity card into the target pipeline stage)

Also forwards events to an optional LEAD_WEBHOOK_URL (n8n / ActivePieces / Slack).
"""

from __future__ import annotations

import asyncio
import ssl
from typing import Any

import httpx

from app.config import settings


def is_crm_bridge_configured() -> bool:
    return bool(
        (settings.plusclouds_api_token or "").strip()
        and (settings.plusclouds_flow_pipeline_id or "").strip()
        and (settings.plusclouds_flow_stage_id or "").strip()
    )


def _extract_id(body: Any) -> str:
    if isinstance(body, dict):
        inner = body.get("data")
        if isinstance(inner, dict) and inner.get("id"):
            return str(inner["id"])
        if body.get("id"):
            return str(body["id"])
    return ""


def _build_ssl_context() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    ctx.maximum_version = ssl.TLSVersion.TLSv1_2
    return ctx


async def _post_with_retry(
    client: httpx.AsyncClient,
    url: str,
    headers: dict[str, str],
    payload: dict[str, Any],
    attempts: int = 2,
) -> httpx.Response:
    last_exc: Exception | None = None
    for idx in range(attempts):
        try:
            resp = await client.post(url, headers=headers, json=payload)
            if resp.status_code in (502, 503, 504) and idx + 1 < attempts:
                await asyncio.sleep(0.5)
                continue
            return resp
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.ReadTimeout, httpx.RemoteProtocolError) as exc:
            last_exc = exc
            if idx + 1 < attempts:
                await asyncio.sleep(0.5)
                continue
            raise
    assert last_exc is not None
    raise last_exc


def _format_lead_title(event: dict[str, Any]) -> str:
    name = (event.get("lead_name") or "").strip() or (event.get("lead_email") or "").strip() or "Website Lead"
    company = (event.get("lead_company") or "").strip()
    slug = (event.get("slug") or "").strip()
    label = f"{name} ({company})" if company else name
    return f"{label} — {slug}" if slug else label


def _format_lead_description(event: dict[str, Any]) -> str:
    lines = [
        f"Source Page: {event.get('host', '')}/{event.get('slug', '')}".strip("/"),
    ]
    for key, title in (
        ("lead_name", "Name"),
        ("lead_email", "Email"),
        ("lead_phone", "Phone"),
        ("lead_company", "Company"),
        ("campaign_tag", "Campaign Tag"),
        ("utm_source", "UTM Source"),
        ("utm_medium", "UTM Medium"),
        ("utm_campaign", "UTM Campaign"),
        ("ref", "Ref"),
        ("target_url", "Page URL"),
        ("lead_note", "Note"),
    ):
        val = (event.get(key) or "").strip()
        if val:
            lines.append(f"{title}: {val}")
    return "\n".join(lines)


def _format_tags(event: dict[str, Any]) -> str:
    parts = ["ai_marketing"]
    for key in ("campaign_tag", "slug", "utm_source"):
        val = (event.get(key) or "").strip()
        if val and val not in parts:
            parts.append(val)
    return ",".join(parts)


async def forward_lead_webhook(event: dict[str, Any]) -> bool:
    webhook_url = (settings.lead_webhook_url or "").strip()
    if not webhook_url.startswith(("http://", "https://")):
        return False
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            resp = await client.post(
                webhook_url,
                json={"source": "plusclouds_ai_marketing_router", "event": event},
            )
            return resp.status_code < 400
    except Exception:
        return False


async def sync_lead_to_plusclouds_crm(event: dict[str, Any]) -> dict[str, Any]:
    """
    Syncs a form_submit event to PlusClouds CRM and places it in the configured
    Flow pipeline stage. Never raises; returns structured sync status.
    """
    result: dict[str, Any] = {
        "synced": False,
        "crm_account_id": "",
        "crm_opportunity_id": "",
        "crm_flow_item_id": "",
        "error": "",
    }
    if not is_crm_bridge_configured():
        return result

    base = settings.plusclouds_api_url.rstrip("/")
    token = settings.plusclouds_api_token.strip()
    pipeline_id = settings.plusclouds_flow_pipeline_id.strip()
    stage_id = settings.plusclouds_flow_stage_id.strip()
    object_type = (settings.plusclouds_flow_object_type or r"NextDeveloper\CRM\Opportunities").strip()
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
        "Content-Type": "application/json",
        "User-Agent": "PlusClouds-AI-Marketing-Router/1.1",
    }

    title = _format_lead_title(event)
    description = _format_lead_description(event)
    tags = _format_tags(event)
    source = (event.get("utm_source") or "").strip() or "ai_marketing"

    timeout = httpx.Timeout(connect=6.0, read=12.0, write=8.0, pool=8.0)
    try:
        async with httpx.AsyncClient(timeout=timeout, verify=_build_ssl_context()) as client:
            # 1. CRM Account (reuse configured fallback or create per lead)
            account_id = (settings.plusclouds_crm_account_id or "").strip()
            if not account_id:
                acc_payload: dict[str, Any] = {
                    "tags": tags,
                    "additional_information": description[:1000],
                }
                if (event.get("lead_email") or "").strip():
                    acc_payload["office_email"] = event["lead_email"].strip()
                if (event.get("lead_phone") or "").strip():
                    acc_payload["office_phone_number"] = event["lead_phone"].strip()

                r_acc = await _post_with_retry(client, f"{base}/crm/accounts", headers, acc_payload)
                if r_acc.status_code not in (200, 201):
                    result["error"] = f"POST /crm/accounts failed ({r_acc.status_code}): {r_acc.text[:240]}"
                    return result
                account_id = _extract_id(r_acc.json())
                if not account_id:
                    result["error"] = "POST /crm/accounts succeeded but returned no id."
                    return result
            result["crm_account_id"] = account_id

            # 2. CRM Opportunity
            opp_payload: dict[str, Any] = {
                "name": title[:200],
                "crm_account_id": account_id,
                "description": description[:2000],
                "source": source[:100],
                "tags": tags[:255],
                "opportunity_stage": "lead",
                "type": "sales",
            }
            r_opp = await _post_with_retry(client, f"{base}/crm/opportunities", headers, opp_payload)
            if r_opp.status_code not in (200, 201):
                result["error"] = f"POST /crm/opportunities failed ({r_opp.status_code}): {r_opp.text[:240]}"
                return result
            opp_id = _extract_id(r_opp.json())
            if not opp_id:
                result["error"] = "POST /crm/opportunities succeeded but returned no id."
                return result
            result["crm_opportunity_id"] = opp_id

            # 3. Flow Pipeline Item (places card into target stage)
            item_payload: dict[str, Any] = {
                "flow_pipeline_id": pipeline_id,
                "flow_stage_id": stage_id,
                "object_type": object_type,
                "object_id": opp_id,
                "title": title[:200],
            }
            r_item = await _post_with_retry(client, f"{base}/flow/items", headers, item_payload)
            if r_item.status_code not in (200, 201):
                result["error"] = f"POST /flow/items failed ({r_item.status_code}): {r_item.text[:240]}"
                return result
            result["crm_flow_item_id"] = _extract_id(r_item.json())
            result["synced"] = True
            return result
    except Exception as exc:
        result["error"] = f"{type(exc).__name__}: {str(exc)[:220]}"
        return result
