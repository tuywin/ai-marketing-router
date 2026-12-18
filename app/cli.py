#!/usr/bin/env python3
"""
PlusClouds AI Marketing Router — Parametric CLI (router-ctl)
Manage custom domains (CNAME), DNS verification, HTML publishing, agent syncing, cache purge, and TLS checks.
"""

import argparse
import json
import sys
from pathlib import Path

import httpx


def _headers(api_key: str) -> dict[str, str]:
    h = {"Content-Type": "application/json"}
    if api_key:
        h["Authorization"] = f"Bearer {api_key}"
    return h


def _print(data, as_json: bool) -> None:
    if as_json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        print(json.dumps(data, ensure_ascii=False, indent=2))


def main() -> int:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--api-url", default="http://127.0.0.1:8080", help="Router API base URL")
    common.add_argument("--api-key", default="", help="ROUTER_API_KEY Bearer token")
    common.add_argument("--json", action="store_true", help="Output formatted JSON")

    parser = argparse.ArgumentParser(prog="router-ctl", description="PlusClouds AI Marketing Router CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)

    # domain
    d = sub.add_parser("domain", parents=[common], help="Domain / CNAME management")
    dsub = d.add_subparsers(dest="action", required=True)

    da = dsub.add_parser("add", parents=[common], help="Register a customer domain")
    da.add_argument("host", help="e.g., go.customer.com")
    da.add_argument("--tenant", default="", help="Customer or brand name")
    da.add_argument("--default-slug", default="", help="Default campaign slug served at root (/)")
    da.add_argument("--verify-now", action="store_true")

    dv = dsub.add_parser("verify", parents=[common], help="Verify live DNS CNAME record")
    dv.add_argument("host")

    dsub.add_parser("list", parents=[common], help="List registered domains")

    dd = dsub.add_parser("delete", parents=[common], help="Delete a domain and its published pages")
    dd.add_argument("host")

    # publish
    p = sub.add_parser("publish", parents=[common], help="Publish an HTML file under a domain and slug")
    p.add_argument("--host", required=True)
    p.add_argument("--slug", required=True)
    p.add_argument("--html-file", required=True, help="Path to HTML file")
    p.add_argument("--campaign-tag", default="")
    p.add_argument("--default", action="store_true", help="Set as domain root page (/)")

    # publish-from-agent
    pa = sub.add_parser("publish-from-agent", parents=[common], help="Pull and publish a page from Component 1 Agent")
    pa.add_argument("--host", required=True)
    pa.add_argument("--agent-slug", required=True)
    pa.add_argument("--slug", default="")
    pa.add_argument("--agent-url", default="")
    pa.add_argument("--agent-api-key", default="")
    pa.add_argument("--default", action="store_true")

    # purge
    pg = sub.add_parser("purge", parents=[common], help="Purge a single page or full domain from cache")
    pg.add_argument("--host", required=True)
    pg.add_argument("--slug", default="")

    # tls-check
    tc = sub.add_parser("tls-check", parents=[common], help="Test the Caddy On-Demand TLS ask endpoint")
    tc.add_argument("domain")

    # stats
    sub.add_parser("stats", parents=[common], help="Show cache and serving statistics")

    args = parser.parse_args()
    base = args.api_url.rstrip("/")
    hdr = _headers(args.api_key)

    with httpx.Client(timeout=60.0) as client:
        if args.cmd == "domain":
            if args.action == "add":
                r = client.post(
                    f"{base}/api/v1/domains",
                    headers=hdr,
                    json={
                        "host": args.host,
                        "tenant_name": args.tenant,
                        "default_slug": args.default_slug,
                        "verify_now": args.verify_now,
                    },
                )
            elif args.action == "verify":
                r = client.post(f"{base}/api/v1/domains/{args.host}/verify", headers=hdr)
            elif args.action == "list":
                r = client.get(f"{base}/api/v1/domains", headers=hdr)
            elif args.action == "delete":
                r = client.delete(f"{base}/api/v1/domains/{args.host}", headers=hdr)
        elif args.cmd == "publish":
            html = Path(args.html_file).expanduser().read_text(encoding="utf-8")
            r = client.post(
                f"{base}/api/v1/pages/publish",
                headers=hdr,
                json={
                    "host": args.host,
                    "slug": args.slug,
                    "html": html,
                    "campaign_tag": args.campaign_tag,
                    "set_as_default": args.default,
                },
            )
        elif args.cmd == "publish-from-agent":
            r = client.post(
                f"{base}/api/v1/pages/publish-from-agent",
                headers=hdr,
                json={
                    "host": args.host,
                    "slug": args.slug,
                    "agent_slug": args.agent_slug,
                    "agent_url": args.agent_url,
                    "agent_api_key": args.agent_api_key,
                    "set_as_default": args.default,
                },
            )
        elif args.cmd == "purge":
            r = client.post(
                f"{base}/api/v1/cache/purge",
                headers=hdr,
                json={"host": args.host, "slug": args.slug},
            )
        elif args.cmd == "tls-check":
            r = client.get(f"{base}/internal/tls/allow", params={"domain": args.domain})
            print(f"HTTP {r.status_code}: {r.text}")
            return 0 if r.status_code == 200 else 1
        elif args.cmd == "stats":
            r = client.get(f"{base}/api/v1/stats", headers=hdr)

        if r.status_code >= 400:
            print(f"Error ({r.status_code}): {r.text}", file=sys.stderr)
            return 1
        _print(r.json(), args.json)
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
