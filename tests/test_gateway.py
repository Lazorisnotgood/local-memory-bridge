from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import httpx

from local_memory_bridge.cli import main
from local_memory_bridge.errors import VaultError
from local_memory_bridge.gateway import build_gateway, validate_gateway
from local_memory_bridge.store import Vault

TOKEN = "SYNTHETIC_GATEWAY_TOKEN_" + "x" * 32


class GatewayTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.vault = Vault(self.root / "vault", b"x" * 32)
        self.addCleanup(self.vault.close)
        self.project = "synthetic-project"
        self.shared = self.vault.save(self.project, "Approved fixture searchable")
        self.policy = {
            "version": 1,
            "project": self.project,
            "records": {self.shared["id"]: 1},
            "allow_writes": False,
        }

    async def request(self, method, path, *, policy=None, auth=True, app=None, **kwargs):
        app = app or build_gateway(self.vault, self.policy if policy is None else policy, TOKEN)
        headers = kwargs.pop("headers", {})
        if auth:
            headers["Authorization"] = "Bearer " + TOKEN
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1"
        ) as client:
            return await client.request(method, path, headers=headers, **kwargs)

    async def test_bearer_required_and_openapi_contains_no_credentials_or_project(self):
        for headers in ({}, {"Authorization": "Bearer wrong"}):
            r = await self.request(
                "POST", "/v1/search", auth=False, headers=headers, json={"query": "fixture"}
            )
            self.assertEqual(r.status_code, 401)
            self.assertNotIn(TOKEN, r.text)
        schema = await self.request("GET", "/openapi.json", auth=False)
        self.assertEqual(schema.status_code, 200)
        self.assertNotIn(TOKEN, schema.text)
        self.assertNotIn(self.project, schema.text)
        self.assertEqual(schema.json()["components"]["securitySchemes"]["bearerAuth"]["type"], "http")
        self.assertEqual(set(schema.json()["paths"]), {"/v1/search", "/v1/records/{id}", "/v1/notes"})

    async def test_search_uses_only_approved_records_even_with_over_200_private_matches(self):
        for i in range(205):
            self.vault.save(self.project, "PRIVATE_MARKER fixture " + str(i))
        r = await self.request("POST", "/v1/search", json={"query": "fixture"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual([x["id"] for x in r.json()["records"]], [self.shared["id"]])
        self.assertNotIn("PRIVATE_MARKER", r.text)
        self.assertEqual(set(r.json()["records"][0]), {"id", "revision", "kind", "content", "next_offset"})
        self.assertEqual(r.headers["cache-control"], "no-store")

    async def test_empty_policy_and_other_project_do_not_share_anything(self):
        empty = {**self.policy, "records": {}}
        self.assertEqual(
            (await self.request("POST", "/v1/search", policy=empty, json={"query": "fixture"})).json()[
                "records"
            ],
            [],
        )
        wrong = {**self.policy, "project": "other-project"}
        r = await self.request("GET", "/v1/records/" + self.shared["id"], policy=wrong)
        self.assertEqual(r.status_code, 404)

    async def test_changed_quarantined_or_deleted_shared_records_are_unavailable(self):
        self.vault.update(self.project, self.shared["id"], "UNAPPROVED_UPDATE", expected_revision=1)
        r = await self.request("GET", "/v1/records/" + self.shared["id"])
        self.assertEqual(r.status_code, 404)
        self.assertNotIn("UNAPPROVED_UPDATE", r.text)
        self.policy["records"][self.shared["id"]] = 2
        self.vault.update(
            self.project, self.shared["id"], "quarantined", expected_revision=2, quarantine=True
        )
        self.policy["records"][self.shared["id"]] = 3
        self.assertEqual((await self.request("GET", "/v1/records/" + self.shared["id"])).status_code, 404)
        self.vault.forget(self.project, self.shared["id"])
        self.assertEqual((await self.request("GET", "/v1/records/" + self.shared["id"])).status_code, 404)

    async def test_internal_and_historical_kinds_are_never_shared(self):
        for kind in ("conversation", "import_plan", "handoff", "task"):
            item = self.vault.save(self.project, "HIDDEN_KIND fixture", kind=kind)
            self.policy["records"][item["id"]] = 1
            self.assertEqual((await self.request("GET", "/v1/records/" + item["id"])).status_code, 404)
        r = await self.request("POST", "/v1/search", json={"query": "HIDDEN_KIND"})
        self.assertEqual(r.json()["records"], [])

    async def test_writes_disabled_by_default_and_enabled_writes_are_sanitized(self):
        count = self.vault.status(self.project)["records"]
        r = await self.request("POST", "/v1/notes", json={"content": "new fixture"})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.vault.status(self.project)["records"], count)
        writable = {**self.policy, "allow_writes": True}
        r = await self.request(
            "POST", "/v1/notes", policy=writable, json={"content": 'password="synthetic secret phrase"'}
        )
        self.assertEqual(r.status_code, 201)
        self.assertTrue(r.json()["quarantined"])
        item = self.vault.get(self.project, r.json()["id"], include_quarantine=True)
        self.assertEqual(item["client"], "muse_app")
        self.assertNotIn("secret phrase", item["content"])
        self.assertEqual(
            (await self.request("GET", "/v1/records/" + item["id"], policy=writable)).status_code, 404
        )

    async def test_note_written_by_gateway_is_visible_through_mcp(self):
        from datetime import timedelta
        import sys
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        r = await self.request(
            "POST",
            "/v1/notes",
            policy={**self.policy, "allow_writes": True},
            json={"content": "Gateway interoperability fixture"},
        )
        self.assertEqual(r.status_code, 201)
        params = StdioServerParameters(
            command=sys.executable,
            args=[str(Path(__file__).with_name("mcp_fixture.py")), str(self.root / "vault"), "muse"],
        )
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write, read_timeout_seconds=timedelta(seconds=20)) as session:
                await session.initialize()
                found = await session.call_tool("memory_search", {"query": "interoperability"})
                self.assertEqual(found.structuredContent["records"][0]["id"], r.json()["id"])

    async def test_rejects_extra_fields_bad_types_and_large_bodies(self):
        for payload in (
            {"query": "fixture", "project": "other"},
            {"query": "fixture", "limit": True},
            {"query": ""},
            {"query": "fixture", "limit": 21},
            [],
        ):
            self.assertEqual((await self.request("POST", "/v1/search", json=payload)).status_code, 400)
        self.assertEqual(
            (
                await self.request(
                    "POST", "/v1/search", content=b"not-json", headers={"Content-Type": "application/json"}
                )
            ).status_code,
            400,
        )
        self.assertEqual(
            (
                await self.request(
                    "POST", "/v1/search", content=b"x" * 65537, headers={"Content-Type": "application/json"}
                )
            ).status_code,
            413,
        )
        self.assertEqual((await self.request("POST", "/v1/search", content=b"{}")).status_code, 415)

    async def test_rejects_untrusted_host_and_browser_origin(self):
        for headers in ({"Host": "attacker.example"}, {"Origin": "https://attacker.example"}):
            self.assertEqual(
                (
                    await self.request("POST", "/v1/search", headers=headers, json={"query": "fixture"})
                ).status_code,
                403,
            )
        app = build_gateway(self.vault, self.policy, TOKEN, public_origin="https://memory.example.com")
        r = await self.request(
            "POST",
            "/v1/search",
            app=app,
            headers={"Host": "memory.example.com", "Origin": "https://memory.example.com"},
            json={"query": "fixture"},
        )
        self.assertEqual(r.status_code, 200)

    async def test_limits_response_size_and_paginates_a_shared_record(self):
        item = self.vault.save(self.project, "bounded " + "\U0001f642" * 9000)
        self.policy["records"][item["id"]] = 1
        r = await self.request("GET", "/v1/records/" + item["id"])
        self.assertLessEqual(len(r.content), 16384)
        self.assertEqual(r.json()["record"]["next_offset"], 1500)
        page = await self.request("GET", "/v1/records/" + item["id"] + "?offset=1500")
        self.assertEqual(len(page.json()["record"]["content"]), 1500)
        self.assertEqual(
            (await self.request("GET", "/v1/records/" + item["id"] + "?offset=-1")).status_code, 400
        )

    async def test_rate_limit_and_internal_errors_do_not_leak_details(self):
        app = build_gateway(self.vault, self.policy, TOKEN, requests_per_minute=2)
        for expected in (200, 200, 429):
            self.assertEqual(
                (await self.request("POST", "/v1/search", app=app, json={"query": "fixture"})).status_code,
                expected,
            )
        with patch.object(self.vault, "get", side_effect=RuntimeError("PRIVATE_EXCEPTION_MARKER")):
            r = await self.request("GET", "/v1/records/" + self.shared["id"])
        self.assertEqual(r.status_code, 500)
        self.assertNotIn("PRIVATE_EXCEPTION_MARKER", r.text)

    async def test_unauthenticated_and_schema_requests_do_not_exhaust_tool_quota(self):
        app = build_gateway(self.vault, self.policy, TOKEN, requests_per_minute=1)
        invalid = await self.request("POST", "/v1/search", app=app, auth=False, json={"query": "fixture"})
        self.assertEqual(invalid.status_code, 401)
        schema = await self.request("GET", "/openapi.json", app=app, auth=False)
        self.assertEqual(schema.status_code, 200)
        valid = await self.request("POST", "/v1/search", app=app, json={"query": "fixture"})
        self.assertEqual(valid.status_code, 200)

    async def test_exact_paths_never_redirect_https_proxy_requests_to_plaintext(self):
        app = build_gateway(self.vault, self.policy, TOKEN, public_origin="https://memory.example.com")
        for path in ("/v1/search/", "/v1/notes/", "/v1/records/" + self.shared["id"] + "/"):
            result = await self.request(
                "POST" if "/records/" not in path else "GET",
                path,
                app=app,
                headers={"Host": "memory.example.com"},
                json={"query": "fixture"},
            )
            self.assertEqual(result.status_code, 404)
            self.assertNotIn("location", result.headers)

    def test_policy_validation_is_strict_and_never_opens_missing_storage(self):
        for change in (
            {"allow_writes": "yes"},
            {"records": {self.shared["id"]: True}},
            {"project": ""},
            {"unexpected": True},
            {"records": {"invalid": 1}},
        ):
            with self.assertRaises(VaultError):
                validate_gateway({**self.policy, **change}, TOKEN)
        for origin in (
            "http://memory.example.com",
            "https://user:secret@memory.example.com",
            "https://memory.example.com/path",
            "https://127.0.0.1",
        ):
            with self.assertRaises(VaultError):
                validate_gateway(self.policy, TOKEN, origin)
        policy = self.root / "policy.json"
        policy.write_text(json.dumps(self.policy))
        missing = self.root / "missing"
        output = io.StringIO()
        with patch.dict(os.environ, {"LMB_GATEWAY_TOKEN": "short"}), redirect_stdout(output):
            code = main(["--vault", str(missing), "gateway-serve", "--policy", str(policy)])
        self.assertEqual(code, 2)
        self.assertFalse(missing.exists())
