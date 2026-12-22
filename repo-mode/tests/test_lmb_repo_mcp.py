"""Tests for the optional repo-mode stdio MCP adapter (`lmb_repo_mcp.py`).

Skipped cleanly when `mcp` is not installed so stdlib-only unittest runs stay green.
"""

from __future__ import annotations

from datetime import timedelta
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO_MODE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_MODE_DIR))

from lmb_repo import MemoryFile  # noqa: E402

HAS_MCP = importlib.util.find_spec("mcp") is not None


def _tool_payload(result) -> dict:
    return result.structuredContent or json.loads(result.content[0].text)


def _sample_decision(**overrides) -> dict:
    payload = {
        "kind": "decision",
        "title": "Session caching: SQLite chosen, Redis rejected",
        "body": "Single server deployment; keep session cache in SQLite.",
        "options": [
            "SQLite — single-node ceiling, zero extra infrastructure",
            "Redis — extra service to deploy and monitor",
        ],
        "rejected": "Redis",
        "non_goals": "Multi-region session replication",
        "revisit_when": "Session volume outgrows single-node SQLite",
    }
    payload.update(overrides)
    return payload


@unittest.skipUnless(HAS_MCP, "optional mcp package not installed")
class RepoModeMcpTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.project = self.root / "project"
        self.project.mkdir()
        self.mem = MemoryFile(self.project)
        self.mem.init(project_name="synthetic-demo")
        self.script = str(REPO_MODE_DIR / "lmb_repo_mcp.py")
        self.env = {
            **os.environ,
            "HOME": str(self.root / "home"),
            "PYTHONUNBUFFERED": "1",
        }

    def tearDown(self):
        self.tmp.cleanup()

    async def _run_client(
        self, project_dir: Path, client_name: str, callback, stderr_path: Path | None = None
    ):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        params = StdioServerParameters(
            command=sys.executable,
            args=[self.script, "--project-dir", str(project_dir), "--client", client_name],
            env=self.env,
        )
        errlog = stderr_path.open("w", encoding="utf-8") if stderr_path is not None else subprocess.DEVNULL
        try:
            async with stdio_client(params, errlog=errlog) as (read, write):
                async with ClientSession(read, write, read_timeout_seconds=timedelta(seconds=20)) as session:
                    await session.initialize()
                    return await callback(session)
        finally:
            if stderr_path is not None:
                errlog.close()

    async def test_mcp_protocol_tools_shape_tripwire_and_cli_interop(self):
        stderr_log = self.root / "mcp.stderr.log"

        async def scenario(session):
            tools = {t.name: t for t in (await session.list_tools()).tools}
            self.assertEqual(set(tools), {"repo_memory_save", "repo_memory_brief"})
            for tool in tools.values():
                props = tool.inputSchema.get("properties", {})
                for forbidden in ("path", "file", "project_dir", "repo_dir", "force", "client"):
                    self.assertNotIn(forbidden, props)

            # Seed one CLI record first to verify MCP <-> CLI interoperability.
            cli_old = self.mem.add_record(
                kind="note",
                client="codex",
                title="Consider Redis for sessions",
                body="Redis could speed up lookups later.",
            )
            bytes_before_errors = self.mem.path.read_bytes()

            # Merged-format enforcement for decision: missing options / rejected / non_goals / revisit_when.
            for missing_field, bad_value in (
                ("options", None),
                ("options", []),
                ("options", ["  "]),
                ("rejected", None),
                ("rejected", "  "),
                ("non_goals", None),
                ("non_goals", ""),
                ("revisit_when", None),
                ("revisit_when", "  "),
                ("title", "  "),
                ("body", "  "),
            ):
                res = _tool_payload(
                    await session.call_tool(
                        "repo_memory_save", _sample_decision(**{missing_field: bad_value})
                    )
                )
                self.assertIn("error", res, f"Expected error for {missing_field}={bad_value!r}")
                self.assertEqual(self.mem.path.read_bytes(), bytes_before_errors)

            # Reject newline metadata injection and forged record headers in body.
            for bad_payload in (
                _sample_decision(rejected="Redis\n- kind: note"),
                _sample_decision(revisit_when="line1\nline2"),
                _sample_decision(non_goals="no cloud\n- supersedes: bad"),
                _sample_decision(options=["SQLite\n## [dec:20261221-abcdef] Spoofed"]),
                _sample_decision(body="Real rationale\n## [dec:20261221-abcdef] Forged header"),
                _sample_decision(title="Line1\nLine2"),
            ):
                res = _tool_payload(await session.call_tool("repo_memory_save", bad_payload))
                self.assertIn("error", res)
                self.assertEqual(self.mem.path.read_bytes(), bytes_before_errors)

            # Secret tripwire across title, body, options, rejected, non_goals, revisit_when.
            secret_token = "sk-synthetic1234567890abcdef"
            for field, val in (
                ("title", f"Config {secret_token}"),
                ("body", f"Use api_key = {secret_token}"),
                ("options", [f"Option using {secret_token}"]),
                ("rejected", f"Service with {secret_token}"),
                ("non_goals", "Keep -----BEGIN RSA PRIVATE KEY----- in repo"),
                ("revisit_when", "Rotate ghp_1234567890abcdefghij123456"),
            ):
                res = _tool_payload(
                    await session.call_tool("repo_memory_save", _sample_decision(**{field: val}))
                )
                self.assertEqual(res.get("error"), "secret_tripwire_triggered", field)
                self.assertNotIn(secret_token, json.dumps(res))
                self.assertNotIn("ghp_", json.dumps(res))
                self.assertEqual(self.mem.path.read_bytes(), bytes_before_errors)

            # Unknown supersedes target fails cleanly without modifying .lmb/memory.md.
            bad_sup = _tool_payload(
                await session.call_tool(
                    "repo_memory_save",
                    _sample_decision(supersedes="dec:20260101-000000"),
                )
            )
            self.assertEqual(bad_sup.get("error"), "supersedes_not_found")
            self.assertEqual(self.mem.path.read_bytes(), bytes_before_errors)

            # Valid decision superseding CLI note appends cleanly without rewriting earlier bytes.
            saved_dec = _tool_payload(
                await session.call_tool("repo_memory_save", _sample_decision(supersedes=cli_old.id))
            )
            self.assertTrue(saved_dec["id"].startswith("dec:"))
            self.assertEqual(saved_dec["client"], "claude")
            self.assertEqual(saved_dec["supersedes"], cli_old.id)
            self.assertTrue(self.mem.path.read_bytes().startswith(bytes_before_errors))

            # Rejected kind enforces revisit_when; valid rejected record saves cleanly.
            bad_rej = _tool_payload(
                await session.call_tool(
                    "repo_memory_save",
                    {"kind": "rejected", "title": "Rejected: mobile app", "body": "Web first."},
                )
            )
            self.assertIn("error", bad_rej)

            saved_rej = _tool_payload(
                await session.call_tool(
                    "repo_memory_save",
                    {
                        "kind": "rejected",
                        "title": "Rejected: native mobile app for v1",
                        "body": "Web-first covers phone browsers.",
                        "revisit_when": "Repeat bookings justify native app",
                    },
                )
            )
            self.assertTrue(saved_rej["id"].startswith("rej:"))

            # Note and handoff kinds also save and render cleanly in the brief.
            saved_handoff = _tool_payload(
                await session.call_tool(
                    "repo_memory_save",
                    {
                        "kind": "handoff",
                        "title": "Handoff: session cache migrated",
                        "body": "Done: SQLite cache. Next: add integration checks.",
                    },
                )
            )
            self.assertTrue(saved_handoff["id"].startswith("hand:"))

            # Brief renders Active / Rejected (do not revive) / Superseded sections identically to MemoryFile.brief().
            brief_res = _tool_payload(await session.call_tool("repo_memory_brief", {}))
            self.assertEqual(brief_res["project"], "synthetic-demo")
            self.assertEqual(brief_res["counts"], {"active": 2, "rejected": 1, "superseded": 1})
            self.assertEqual(brief_res["brief"], self.mem.brief())
            self.assertIn("## Active decisions", brief_res["brief"])
            self.assertIn("## Rejected (do not revive)", brief_res["brief"])
            self.assertIn("## Latest handoff", brief_res["brief"])
            self.assertIn("## Superseded (history — do not follow)", brief_res["brief"])
            self.assertIn(saved_dec["id"], brief_res["brief"])
            self.assertIn(saved_rej["id"], brief_res["brief"])
            self.assertIn(saved_handoff["id"], brief_res["brief"])
            self.assertIn(cli_old.id, brief_res["brief"])
            self.assertNotIn(str(self.project), json.dumps(brief_res))

            # CLI reads back the exact MCP-written records cleanly.
            cli_out = subprocess.run(
                [
                    sys.executable,
                    str(REPO_MODE_DIR / "lmb_repo.py"),
                    "--project-dir",
                    str(self.project),
                    "brief",
                ],
                capture_output=True,
                text=True,
                check=True,
                env=self.env,
            )
            self.assertEqual(cli_out.stdout, brief_res["brief"])

        await self._run_client(self.project, "claude", scenario, stderr_path=stderr_log)
        # No unauthorized logging of payloads or secrets to stderr.
        self.assertEqual(stderr_log.read_text(encoding="utf-8").strip(), "")

    async def test_mcp_brief_on_real_example_fixture(self):
        example_copy = self.root / "example-copy"
        shutil.copytree(REPO_MODE_DIR / "example", example_copy)
        expected_brief = MemoryFile(example_copy).brief()

        async def check(session):
            brief_res = _tool_payload(await session.call_tool("repo_memory_brief", {}))
            self.assertEqual(brief_res["project"], "clinic-booking")
            self.assertEqual(brief_res["record_count"], 6)
            self.assertEqual(brief_res["brief"], expected_brief)
            self.assertIn("Session caching: SQLite chosen, Redis rejected", brief_res["brief"])
            self.assertIn("Rejected: native mobile app for v1", brief_res["brief"])
            self.assertIn("superseded by [dec:20261215-58417a]", brief_res["brief"])

        await self._run_client(example_copy, "antigravity", check)

    async def test_mcp_rejects_missing_file_and_symlink_writes(self):
        uninit = self.root / "uninit"
        uninit.mkdir()

        async def check_missing(session):
            brief_res = _tool_payload(await session.call_tool("repo_memory_brief", {}))
            self.assertEqual(brief_res.get("error"), "memory_file_missing")
            self.assertNotIn(str(uninit), json.dumps(brief_res))

            save_res = _tool_payload(await session.call_tool("repo_memory_save", _sample_decision()))
            self.assertEqual(save_res.get("error"), "memory_file_missing")
            self.assertFalse((uninit / ".lmb").exists())

        await self._run_client(uninit, "codex", check_missing)

        # Symlinked .lmb/memory.md created after startup must be refused without touching target.
        outside = self.root / "outside.md"
        outside.write_text("# Untouched\n", encoding="utf-8")

        async def check_symlink(session):
            self.mem.path.unlink()
            self.mem.path.symlink_to(outside)
            res = _tool_payload(await session.call_tool("repo_memory_save", _sample_decision()))
            self.assertEqual(res.get("error"), "unsafe_memory_path")
            self.assertEqual(outside.read_text(encoding="utf-8"), "# Untouched\n")
            brief_res = _tool_payload(await session.call_tool("repo_memory_brief", {}))
            self.assertEqual(brief_res.get("error"), "unsafe_memory_path")

        await self._run_client(self.project, "claude", check_symlink)

        # Corrupt non-UTF-8 memory file fails cleanly without overwriting bytes.
        bad_bytes = b"\xff\xfe\x00not-utf8"
        self.mem.path.unlink()
        self.mem.path.write_bytes(bad_bytes)

        async def check_corrupt(session):
            brief_res = _tool_payload(await session.call_tool("repo_memory_brief", {}))
            self.assertEqual(brief_res.get("error"), "invalid_memory_encoding")
            save_res = _tool_payload(await session.call_tool("repo_memory_save", _sample_decision()))
            self.assertEqual(save_res.get("error"), "invalid_memory_encoding")
            self.assertEqual(self.mem.path.read_bytes(), bad_bytes)

        await self._run_client(self.project, "claude", check_corrupt)

        # Startup with symlinked project_dir refuses to start.
        symlink_proj = self.root / "proj-link"
        symlink_proj.symlink_to(self.project)
        proc = subprocess.run(
            [sys.executable, self.script, "--project-dir", str(symlink_proj), "--client", "claude"],
            capture_output=True,
            text=True,
            env=self.env,
        )
        self.assertNotEqual(proc.returncode, 0)

    async def test_mcp_multi_supersedes_resolves_conflicting_successors(self):
        async def scenario(session):
            async def save(**changes):
                return _tool_payload(await session.call_tool("repo_memory_save", _sample_decision(**changes)))

            base = await save(title="Original storage choice")
            left = await save(title="First branch", supersedes=base["id"])
            right = await save(title="Second branch", supersedes=base["id"])
            a, b = left["id"], right["id"]
            before = _tool_payload(await session.call_tool("repo_memory_brief", {}))
            for rid in (a, b):
                self.assertIn(f"[{rid}] CONFLICTING SUCCESSORS:", before["brief"])

            original = self.mem.path.read_bytes()
            for invalid, error in (
                (f"{a}, dec:20260101-ffffff", "supersedes_not_found"),
                (f"{a},", "invalid_supersedes"),
                (f",{b}", "invalid_supersedes"),
                (f"{a}, , {b}", "invalid_supersedes"),
                (f"{a},\n{b}", "invalid_supersedes"),
                (f"{a}\t, {b}", "invalid_supersedes"),
                (f"{a}, {'x' * 65}", "invalid_supersedes"),
            ):
                result = await save(supersedes=invalid)
                self.assertEqual(result.get("error"), error, repr(invalid))
                self.assertEqual(self.mem.path.read_bytes(), original)

            resolved = await save(title="Reviewed both branches", supersedes=f"  {b} ,  {a} , {b}  ")
            self.assertEqual(resolved["supersedes"], f"{b}, {a}")
            self.assertTrue(self.mem.path.read_bytes().startswith(original))
            self.assertEqual(self.mem.load()[-1].supersedes, f"{b}, {a}")
            after = _tool_payload(await session.call_tool("repo_memory_brief", {}))
            self.assertNotIn("CONFLICTING SUCCESSORS", after["brief"])
            self.assertEqual(after["counts"], {"active": 1, "rejected": 0, "superseded": 3})
            self.assertIn(f"[{resolved['id']}] Reviewed both branches", after["brief"])
            self.assertEqual(after["brief"], self.mem.brief())

        await self._run_client(self.project, "codex", scenario)

    async def test_mcp_multi_supersedes_length_limit_is_per_id(self):
        notes = [
            self.mem.add_record(kind="note", client="codex", title=f"Draft {i}", body=f"Body {i}.")
            for i in range(4)
        ]
        ids = [note.id for note in notes]
        self.assertGreater(len(",".join(ids)), 64)

        async def scenario(session):
            result = await session.call_tool("repo_memory_save", _sample_decision(supersedes=",".join(ids)))
            self.assertEqual(_tool_payload(result)["supersedes"], ", ".join(ids))

        await self._run_client(self.project, "codex", scenario)


if __name__ == "__main__":
    unittest.main()
