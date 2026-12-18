import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import redis

from app.config import settings
from app.dns_check import normalize_host


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def _clean_slug(slug: str) -> str:
    return slug.strip().strip("/").lower()


class CacheLayer:
    """
    Uses Redis 7 in production; falls back gracefully to an in-memory dict
    when Redis is unavailable (e.g., local unit testing).
    """

    def __init__(self, redis_url: str, ttl_seconds: int):
        self.redis_url = redis_url
        self.ttl_seconds = ttl_seconds
        self._mem: dict[str, str] = {}
        self._client: redis.Redis | None = None
        self.backend_name = "memory"
        self._connect()

    def _connect(self) -> None:
        if not self.redis_url:
            return
        try:
            client = redis.from_url(
                self.redis_url,
                decode_responses=True,
                socket_connect_timeout=1.5,
                socket_timeout=1.5,
            )
            client.ping()
            self._client = client
            self.backend_name = "redis"
        except Exception:
            self._client = None
            self.backend_name = "memory"

    @staticmethod
    def page_key(host: str, slug: str) -> str:
        return f"lp:{normalize_host(host)}:{_clean_slug(slug)}"

    @staticmethod
    def domain_meta_key(host: str) -> str:
        return f"domain:{normalize_host(host)}"

    def get(self, key: str) -> str | None:
        if self._client is not None:
            try:
                return self._client.get(key)
            except Exception:
                self._client = None
                self.backend_name = "memory"
        return self._mem.get(key)

    def set(self, key: str, value: str, ttl: int | None = None) -> None:
        exp = ttl or self.ttl_seconds
        if self._client is not None:
            try:
                self._client.setex(key, exp, value)
                return
            except Exception:
                self._client = None
                self.backend_name = "memory"
        self._mem[key] = value

    def delete(self, key: str) -> int:
        if self._client is not None:
            try:
                return int(self._client.delete(key))
            except Exception:
                self._client = None
                self.backend_name = "memory"
        return 1 if self._mem.pop(key, None) is not None else 0

    def delete_prefix(self, prefix: str) -> int:
        if self._client is not None:
            try:
                keys = list(self._client.scan_iter(match=f"{prefix}*"))
                if not keys:
                    return 0
                return int(self._client.delete(*keys))
            except Exception:
                self._client = None
                self.backend_name = "memory"
        to_del = [k for k in self._mem if k.startswith(prefix)]
        for k in to_del:
            del self._mem[k]
        return len(to_del)

    def stats(self) -> dict[str, Any]:
        if self._client is not None:
            try:
                info = self._client.info(section="stats")
                keys_count = sum(1 for _ in self._client.scan_iter(match="lp:*"))
                return {
                    "backend": "redis",
                    "cached_pages": keys_count,
                    "keyspace_hits": info.get("keyspace_hits", 0),
                    "keyspace_misses": info.get("keyspace_misses", 0),
                }
            except Exception:
                self._client = None
                self.backend_name = "memory"
        return {
            "backend": "memory",
            "cached_pages": sum(1 for k in self._mem if k.startswith("lp:")),
        }


class RouterStore:
    def __init__(self, db_path: Path | None = None):
        self.db_path = db_path or settings.db_path
        self.cache = CacheLayer(settings.redis_url, settings.cache_ttl_seconds)
        self._init_db()

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._conn() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS domains (
                    host TEXT PRIMARY KEY,
                    tenant_name TEXT DEFAULT '',
                    default_slug TEXT DEFAULT '',
                    verified INTEGER NOT NULL DEFAULT 0,
                    active INTEGER NOT NULL DEFAULT 1,
                    verified_at TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS published_pages (
                    host TEXT NOT NULL,
                    slug TEXT NOT NULL,
                    html TEXT NOT NULL,
                    campaign_tag TEXT DEFAULT '',
                    version INTEGER NOT NULL DEFAULT 1,
                    source_version INTEGER NOT NULL DEFAULT 1,
                    hits INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (host, slug)
                );

                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    host TEXT DEFAULT '',
                    slug TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    campaign_tag TEXT DEFAULT '',
                    utm_source TEXT DEFAULT '',
                    utm_medium TEXT DEFAULT '',
                    utm_campaign TEXT DEFAULT '',
                    ref TEXT DEFAULT '',
                    cta_label TEXT DEFAULT '',
                    target_url TEXT DEFAULT '',
                    lead_name TEXT DEFAULT '',
                    lead_email TEXT DEFAULT '',
                    lead_phone TEXT DEFAULT '',
                    lead_company TEXT DEFAULT '',
                    lead_note TEXT DEFAULT '',
                    crm_synced INTEGER NOT NULL DEFAULT 0,
                    crm_account_id TEXT DEFAULT '',
                    crm_opportunity_id TEXT DEFAULT '',
                    crm_flow_item_id TEXT DEFAULT '',
                    crm_error TEXT DEFAULT '',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_events_slug_type ON events (slug, event_type);
                CREATE INDEX IF NOT EXISTS idx_events_campaign ON events (campaign_tag);
                """
            )

    # --- DOMAINS ---
    def upsert_domain(self, host: str, tenant_name: str = "", default_slug: str = "", verified: bool = False) -> dict[str, Any]:
        clean = normalize_host(host)
        slug = _clean_slug(default_slug)
        now = _now_iso()
        verified_at = now if verified else ""

        with self._conn() as conn:
            existing = conn.execute("SELECT * FROM domains WHERE host = ?", (clean,)).fetchone()
            if existing:
                new_verified = 1 if (verified or existing["verified"]) else 0
                new_ver_at = existing["verified_at"] or verified_at
                conn.execute(
                    """
                    UPDATE domains
                    SET tenant_name = ?, default_slug = ?, verified = ?, verified_at = ?, active = 1, updated_at = ?
                    WHERE host = ?
                    """,
                    (
                        tenant_name or existing["tenant_name"],
                        slug or existing["default_slug"],
                        new_verified,
                        new_ver_at,
                        now,
                        clean,
                    ),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO domains (host, tenant_name, default_slug, verified, active, verified_at, created_at, updated_at)
                    VALUES (?, ?, ?, ?, 1, ?, ?, ?)
                    """,
                    (clean, tenant_name, slug, 1 if verified else 0, verified_at, now, now),
                )

        self.cache.delete(self.cache.domain_meta_key(clean))
        return self.get_domain(clean)  # type: ignore[return-value]

    def update_domain(
        self,
        host: str,
        tenant_name: str | None = None,
        default_slug: str | None = None,
        active: bool | None = None,
        verified: bool | None = None,
    ) -> dict[str, Any] | None:
        clean = normalize_host(host)
        existing = self.get_domain(clean)
        if not existing:
            return None

        now = _now_iso()
        new_tenant = existing["tenant_name"] if tenant_name is None else tenant_name
        new_slug = existing["default_slug"] if default_slug is None else _clean_slug(default_slug)
        new_active = existing["active"] if active is None else bool(active)
        new_verified = existing["verified"] if verified is None else bool(verified)
        new_ver_at = existing["verified_at"] or (now if new_verified else "")

        with self._conn() as conn:
            conn.execute(
                """
                UPDATE domains
                SET tenant_name = ?, default_slug = ?, active = ?, verified = ?, verified_at = ?, updated_at = ?
                WHERE host = ?
                """,
                (new_tenant, new_slug, 1 if new_active else 0, 1 if new_verified else 0, new_ver_at, now, clean),
            )

        self.cache.delete(self.cache.domain_meta_key(clean))
        if not new_active:
            self.cache.delete_prefix(f"lp:{clean}:")
        return self.get_domain(clean)

    def get_domain(self, host: str) -> dict[str, Any] | None:
        clean = normalize_host(host)
        cached = self.cache.get(self.cache.domain_meta_key(clean))
        if cached:
            try:
                return json.loads(cached)
            except Exception:
                pass
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM domains WHERE host = ?", (clean,)).fetchone()
        if not row:
            return None
        data = {
            "host": row["host"],
            "tenant_name": row["tenant_name"],
            "default_slug": row["default_slug"],
            "verified": bool(row["verified"]),
            "active": bool(row["active"]),
            "verified_at": row["verified_at"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
        self.cache.set(self.cache.domain_meta_key(clean), json.dumps(data), ttl=300)
        return data

    def list_domains(self) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT d.*,
                       (SELECT COUNT(*) FROM published_pages p WHERE p.host = d.host) AS page_count,
                       (SELECT COALESCE(SUM(p.hits), 0) FROM published_pages p WHERE p.host = d.host) AS total_hits
                FROM domains d
                ORDER BY d.updated_at DESC
                """
            ).fetchall()
        result = []
        for r in rows:
            item = dict(r)
            item["verified"] = bool(item["verified"])
            item["active"] = bool(item["active"])
            result.append(item)
        return result

    def delete_domain(self, host: str) -> bool:
        clean = normalize_host(host)
        with self._conn() as conn:
            row = conn.execute("SELECT host FROM domains WHERE host = ?", (clean,)).fetchone()
            if not row:
                return False
            conn.execute("DELETE FROM published_pages WHERE host = ?", (clean,))
            conn.execute("DELETE FROM domains WHERE host = ?", (clean,))
        self.cache.delete(self.cache.domain_meta_key(clean))
        self.cache.delete_prefix(f"lp:{clean}:")
        return True

    def is_tls_allowed(self, domain: str) -> tuple[bool, str]:
        clean = normalize_host(domain)
        if not clean:
            return False, "empty_domain"
        if clean == normalize_host(settings.cname_target):
            return True, "cname_target"
        rec = self.get_domain(clean)
        if not rec:
            return False, "unregistered_domain"
        if not rec["active"]:
            return False, "inactive_domain"
        if settings.tls_require_verified and not rec["verified"]:
            return False, "unverified_domain"
        return True, "allowed"

    # --- PUBLISHED PAGES & CACHE ---
    def publish_page(
        self,
        host: str,
        slug: str,
        html: str,
        campaign_tag: str = "",
        source_version: int = 1,
        set_as_default: bool = False,
    ) -> dict[str, Any]:
        clean_host = normalize_host(host)
        clean_slug = _clean_slug(slug)
        now = _now_iso()

        # Auto-register domain as unverified if it does not exist yet
        if not self.get_domain(clean_host):
            self.upsert_domain(clean_host, default_slug=clean_slug if set_as_default else "")
        elif set_as_default:
            self.update_domain(clean_host, default_slug=clean_slug)

        with self._conn() as conn:
            row = conn.execute(
                "SELECT version, created_at FROM published_pages WHERE host = ? AND slug = ?",
                (clean_host, clean_slug),
            ).fetchone()
            version = (int(row["version"]) + 1) if row else 1
            created_at = row["created_at"] if row else now

            conn.execute(
                """
                INSERT INTO published_pages (host, slug, html, campaign_tag, version, source_version, hits, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?)
                ON CONFLICT(host, slug) DO UPDATE SET
                    html = excluded.html,
                    campaign_tag = excluded.campaign_tag,
                    version = excluded.version,
                    source_version = excluded.source_version,
                    updated_at = excluded.updated_at
                """,
                (clean_host, clean_slug, html, campaign_tag, version, source_version, created_at, now),
            )

        # Single-key cache update (invalidate + warm)
        key = self.cache.page_key(clean_host, clean_slug)
        self.cache.set(key, html)

        return {
            "host": clean_host,
            "slug": clean_slug,
            "version": version,
            "source_version": source_version,
            "campaign_tag": campaign_tag,
            "cache_key": key,
            "cache_backend": self.cache.backend_name,
            "html_bytes": len(html.encode("utf-8")),
            "updated_at": now,
        }

    def fetch_html_for_serving(self, host: str, slug: str) -> tuple[str | None, str, bool]:
        """Returns (html, resolved_slug, cache_hit)."""
        clean_host = normalize_host(host)
        clean_slug = _clean_slug(slug)

        if not clean_slug:
            dom = self.get_domain(clean_host)
            if dom and dom.get("default_slug"):
                clean_slug = dom["default_slug"]
            else:
                return None, "", False

        key = self.cache.page_key(clean_host, clean_slug)
        cached = self.cache.get(key)
        if cached is not None:
            self._increment_hits(clean_host, clean_slug)
            return cached, clean_slug, True

        with self._conn() as conn:
            row = conn.execute(
                "SELECT html FROM published_pages WHERE host = ? AND slug = ?",
                (clean_host, clean_slug),
            ).fetchone()
        if not row:
            return None, clean_slug, False

        html = row["html"]
        self.cache.set(key, html)
        self._increment_hits(clean_host, clean_slug)
        return html, clean_slug, False

    def _increment_hits(self, host: str, slug: str) -> None:
        try:
            with self._conn() as conn:
                conn.execute(
                    "UPDATE published_pages SET hits = hits + 1 WHERE host = ? AND slug = ?",
                    (host, slug),
                )
        except Exception:
            pass

    def purge_cache(self, host: str, slug: str = "") -> dict[str, Any]:
        clean_host = normalize_host(host)
        clean_slug = _clean_slug(slug)
        if clean_slug:
            removed = self.cache.delete(self.cache.page_key(clean_host, clean_slug))
            scope = f"{clean_host}/{clean_slug}"
        else:
            removed = self.cache.delete_prefix(f"lp:{clean_host}:")
            scope = f"{clean_host}/*"
        return {"purged": removed, "scope": scope, "cache_backend": self.cache.backend_name}

    def list_pages(self, host: str = "") -> list[dict[str, Any]]:
        with self._conn() as conn:
            if host:
                rows = conn.execute(
                    """
                    SELECT host, slug, campaign_tag, version, source_version, hits, LENGTH(html) AS html_bytes, updated_at
                    FROM published_pages WHERE host = ? ORDER BY updated_at DESC
                    """,
                    (normalize_host(host),),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT host, slug, campaign_tag, version, source_version, hits, LENGTH(html) AS html_bytes, updated_at
                    FROM published_pages ORDER BY updated_at DESC
                    """
                ).fetchall()
        return [dict(r) for r in rows]

    def delete_page(self, host: str, slug: str) -> bool:
        clean_host = normalize_host(host)
        clean_slug = _clean_slug(slug)
        with self._conn() as conn:
            cur = conn.execute(
                "DELETE FROM published_pages WHERE host = ? AND slug = ?",
                (clean_host, clean_slug),
            )
            deleted = cur.rowcount > 0
        self.cache.delete(self.cache.page_key(clean_host, clean_slug))
        return deleted

    # --- TRACKING & FUNNEL EVENTS (Component 3) ---
    def log_event(self, host: str, ev: dict[str, Any]) -> dict[str, Any]:
        clean_host = normalize_host(host) if host else ""
        clean_slug = _clean_slug(str(ev.get("slug", "")))
        now = _now_iso()
        with self._conn() as conn:
            cur = conn.execute(
                """
                INSERT INTO events (
                    host, slug, event_type, campaign_tag, utm_source, utm_medium, utm_campaign,
                    ref, cta_label, target_url, lead_name, lead_email, lead_phone, lead_company,
                    lead_note, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    clean_host,
                    clean_slug,
                    str(ev.get("event_type", "")),
                    str(ev.get("campaign_tag", "")),
                    str(ev.get("utm_source", "")),
                    str(ev.get("utm_medium", "")),
                    str(ev.get("utm_campaign", "")),
                    str(ev.get("ref", "")),
                    str(ev.get("cta_label", "")),
                    str(ev.get("target_url", "")),
                    str(ev.get("lead_name", "")),
                    str(ev.get("lead_email", "")),
                    str(ev.get("lead_phone", "")),
                    str(ev.get("lead_company", "")),
                    str(ev.get("lead_note", "")),
                    now,
                ),
            )
            ev_id = int(cur.lastrowid)
        return {
            "id": ev_id,
            "host": clean_host,
            "slug": clean_slug,
            **{k: ev.get(k, "") for k in (
                "event_type", "campaign_tag", "utm_source", "utm_medium", "utm_campaign",
                "ref", "cta_label", "target_url", "lead_name", "lead_email", "lead_phone",
                "lead_company", "lead_note",
            )},
            "crm_synced": 0,
            "crm_account_id": "",
            "crm_opportunity_id": "",
            "crm_flow_item_id": "",
            "crm_error": "",
            "created_at": now,
        }

    def update_event_crm_status(
        self,
        event_id: int,
        synced: bool,
        crm_account_id: str = "",
        crm_opportunity_id: str = "",
        crm_flow_item_id: str = "",
        crm_error: str = "",
    ) -> None:
        with self._conn() as conn:
            conn.execute(
                """
                UPDATE events
                SET crm_synced = ?, crm_account_id = ?, crm_opportunity_id = ?, crm_flow_item_id = ?, crm_error = ?
                WHERE id = ?
                """,
                (1 if synced else 0, crm_account_id, crm_opportunity_id, crm_flow_item_id, crm_error, event_id),
            )

    def list_unsynced_leads(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT * FROM events
                WHERE event_type = 'form_submit' AND crm_synced = 0
                ORDER BY id ASC LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_funnel_stats(self, slug: str = "", host: str = "", campaign_tag: str = "") -> dict[str, Any]:
        clauses: list[str] = []
        params: list[Any] = []
        if slug.strip():
            clauses.append("slug = ?")
            params.append(_clean_slug(slug))
        if host.strip():
            clauses.append("host = ?")
            params.append(normalize_host(host))
        if campaign_tag.strip():
            clauses.append("campaign_tag = ?")
            params.append(campaign_tag.strip())

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        lead_where = f"{where_sql} AND event_type = 'form_submit'" if where_sql else "WHERE event_type = 'form_submit'"

        with self._conn() as conn:
            count_rows = conn.execute(
                f"SELECT event_type, COUNT(*) AS cnt FROM events {where_sql} GROUP BY event_type",
                params,
            ).fetchall()
            synced_row = conn.execute(
                f"SELECT COUNT(*) AS cnt FROM events {lead_where} AND crm_synced = 1",
                params,
            ).fetchone()
            leads_rows = conn.execute(
                f"SELECT * FROM events {lead_where} ORDER BY id DESC LIMIT 50",
                params,
            ).fetchall()
            recent_rows = conn.execute(
                f"SELECT * FROM events {where_sql} ORDER BY id DESC LIMIT 30",
                params,
            ).fetchall()

        counts = {r["event_type"]: int(r["cnt"]) for r in count_rows}
        return {
            "filters": {"slug": slug, "host": host, "campaign_tag": campaign_tag},
            "pageviews": counts.get("pageview", 0),
            "cta_clicks": counts.get("cta_click", 0),
            "whatsapp_clicks": counts.get("whatsapp_click", 0),
            "form_submits": counts.get("form_submit", 0),
            "crm_synced_leads": int(synced_row["cnt"]) if synced_row else 0,
            "leads": [dict(r) for r in leads_rows],
            "recent_events": [dict(r) for r in recent_rows],
        }


store = RouterStore()
