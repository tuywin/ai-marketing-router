import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

os.environ["REDIS_URL"] = ""
os.environ["ROUTER_API_KEY"] = ""

from fastapi.testclient import TestClient

import app.main as main_mod
import app.storage as storage_mod
from app.config import settings
from app.storage import RouterStore


class RouterAPITests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.orig_redis_url = settings.redis_url
        self.orig_api_key = settings.router_api_key
        self.orig_pc_token = settings.plusclouds_api_token
        self.orig_pc_pipe = settings.plusclouds_flow_pipeline_id
        self.orig_pc_stage = settings.plusclouds_flow_stage_id
        settings.redis_url = ""
        settings.router_api_key = ""
        settings.plusclouds_api_token = ""
        settings.plusclouds_flow_pipeline_id = ""
        settings.plusclouds_flow_stage_id = ""

        self.test_store = RouterStore(db_path=Path(self.tmpdir.name) / "router.db")
        self.orig_main_store = main_mod.store
        self.orig_storage_store = storage_mod.store
        main_mod.store = self.test_store
        storage_mod.store = self.test_store

        self.client = TestClient(main_mod.app)

    def tearDown(self) -> None:
        main_mod.store = self.orig_main_store
        storage_mod.store = self.orig_storage_store
        settings.redis_url = self.orig_redis_url
        settings.router_api_key = self.orig_api_key
        settings.plusclouds_api_token = self.orig_pc_token
        settings.plusclouds_flow_pipeline_id = self.orig_pc_pipe
        settings.plusclouds_flow_stage_id = self.orig_pc_stage
        self.tmpdir.cleanup()

    def test_health_and_openapi(self) -> None:
        resp = self.client.get("/api/v1/health")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["status"], "ok")
        self.assertEqual(data["cache"]["backend"], "memory")

        openapi_resp = self.client.get("/openapi.json")
        self.assertEqual(openapi_resp.status_code, 200)
        self.assertIn("paths", openapi_resp.json())

    def test_domain_registration_and_tls_gate(self) -> None:
        create_resp = self.client.post(
            "/api/v1/domains",
            json={
                "host": "go.test.example",
                "tenant_name": "Test Tenant",
                "default_slug": "promo",
            },
        )
        self.assertEqual(create_resp.status_code, 200)
        self.assertEqual(create_resp.json()["domain"]["host"], "go.test.example")

        evil_tls = self.client.get("/internal/tls/allow", params={"domain": "evil.example"})
        self.assertEqual(evil_tls.status_code, 403)

        unverified_tls = self.client.get("/internal/tls/allow", params={"domain": "go.test.example"})
        self.assertEqual(unverified_tls.status_code, 403)

        patch_resp = self.client.patch(
            "/api/v1/domains/go.test.example",
            json={"verified": True},
        )
        self.assertEqual(patch_resp.status_code, 200)
        self.assertEqual(patch_resp.json()["domain"]["verified"], 1)

        verified_tls = self.client.get("/internal/tls/allow", params={"domain": "go.test.example"})
        self.assertEqual(verified_tls.status_code, 200)

    def test_publish_serve_purge_and_default_slug(self) -> None:
        self.client.post(
            "/api/v1/domains",
            json={
                "host": "go.test.example",
                "tenant_name": "Test Tenant",
                "default_slug": "promo",
            },
        )
        self.client.patch("/api/v1/domains/go.test.example", json={"verified": True})

        html_doc = "<!DOCTYPE html><html><body><h1>Promo Page</h1></body></html>"
        pub_resp = self.client.post(
            "/api/v1/pages/publish",
            json={
                "host": "go.test.example",
                "slug": "promo",
                "html": html_doc,
                "campaign_tag": "camp_1",
                "set_as_default": True,
            },
        )
        self.assertEqual(pub_resp.status_code, 200)
        self.assertTrue(pub_resp.json()["published"])

        first_get = self.client.get("/promo", headers={"Host": "go.test.example"})
        self.assertEqual(first_get.status_code, 200)
        self.assertEqual(first_get.headers.get("X-Cache"), "HIT")
        self.assertIn("Promo Page", first_get.text)

        purge_resp = self.client.post(
            "/api/v1/cache/purge",
            json={"host": "go.test.example", "slug": "promo"},
        )
        self.assertEqual(purge_resp.status_code, 200)

        after_purge_get = self.client.get("/promo", headers={"Host": "go.test.example"})
        self.assertEqual(after_purge_get.status_code, 200)
        self.assertEqual(after_purge_get.headers.get("X-Cache"), "MISS")

        root_get = self.client.get("/", headers={"Host": "go.test.example"})
        self.assertEqual(root_get.status_code, 200)
        self.assertIn("Promo Page", root_get.text)

    def test_auth_guard(self) -> None:
        settings.router_api_key = "secret-test"
        unauth_resp = self.client.get("/api/v1/domains")
        self.assertEqual(unauth_resp.status_code, 401)

        auth_resp = self.client.get(
            "/api/v1/domains",
            headers={"Authorization": "Bearer secret-test"},
        )
        self.assertEqual(auth_resp.status_code, 200)

    def test_track_funnel_and_crm_sync_with_retry(self) -> None:
        pv = self.client.post(
            "/api/track",
            headers={"Host": "ai-marketing.plusclouds.com"},
            json={"slug": "rack-gpu-pro-128gb", "event_type": "pageview", "campaign_tag": "mp_rackgpu"},
        )
        self.assertEqual(pv.status_code, 200)
        self.assertTrue(pv.json()["ok"])

        # Lead captured while CRM bridge is unconfigured stays unsynced locally
        lead_1 = self.client.post(
            "/api/track",
            headers={"Host": "ai-marketing.plusclouds.com"},
            json={
                "slug": "rack-gpu-pro-128gb",
                "event_type": "form_submit",
                "campaign_tag": "mp_rackgpu",
                "utm_source": "linkedin",
                "lead_name": "Ada Lovelace",
                "lead_email": "ada@example.com",
                "lead_company": "Analytical Labs",
            },
        )
        self.assertEqual(lead_1.status_code, 200)
        self.assertFalse(lead_1.json()["crm_synced"])

        # Configure CRM bridge and verify immediate sync + retry-unsynced
        settings.plusclouds_api_token = "dummy-token"
        settings.plusclouds_flow_pipeline_id = "pipe-1"
        settings.plusclouds_flow_stage_id = "stage-1"

        mock_ok = AsyncMock(
            return_value={
                "synced": True,
                "crm_account_id": "acc-1",
                "crm_opportunity_id": "opp-1",
                "crm_flow_item_id": "item-1",
                "error": "",
            }
        )
        with patch.object(main_mod, "sync_lead_to_plusclouds_crm", mock_ok):
            lead_2 = self.client.post(
                "/api/v1/track",
                headers={"Host": "ai-marketing.plusclouds.com"},
                json={
                    "slug": "rack-gpu-pro-128gb",
                    "event_type": "form_submit",
                    "campaign_tag": "mp_rackgpu",
                    "lead_name": "Grace Hopper",
                    "lead_email": "grace@example.com",
                },
            )
            self.assertEqual(lead_2.status_code, 200)
            self.assertTrue(lead_2.json()["crm_synced"])
            self.assertEqual(lead_2.json()["crm_flow_item_id"], "item-1")

            retry_resp = self.client.post("/api/v1/funnel/retry-unsynced")
            self.assertEqual(retry_resp.status_code, 200)
            self.assertEqual(retry_resp.json()["attempted"], 1)
            self.assertEqual(retry_resp.json()["synced"], 1)

        funnel = self.client.get("/api/v1/funnel", params={"slug": "rack-gpu-pro-128gb"})
        self.assertEqual(funnel.status_code, 200)
        fdata = funnel.json()
        self.assertEqual(fdata["pageviews"], 1)
        self.assertEqual(fdata["form_submits"], 2)
        self.assertEqual(fdata["crm_synced_leads"], 2)


if __name__ == "__main__":
    unittest.main()
