import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from local_memory_bridge.config import generate_configs
from local_memory_bridge.connections import prepare_connections, apply_connections, rollback_connection
from local_memory_bridge.errors import VaultError
from local_memory_bridge.server import build_server
from local_memory_bridge.store import Vault


class MuseTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)

    def test_muse_snippet_uses_documented_schema_and_explicit_client(self):
        output = self.root / "snippets"
        result = generate_configs(output, self.root / "vault", "shared", clients=("muse",))
        self.assertEqual(result["clients"], ["muse"])
        self.assertFalse((output / "claude.json").exists())
        config = json.loads((output / "muse.json").read_text())
        self.assertEqual(config["schema_version"], 1)
        entry = config["mcp_servers"]["local_memory_bridge"]
        self.assertEqual(entry["transport"], "stdio")
        self.assertTrue(entry["enabled"])
        self.assertEqual(entry["mode"], "optional")
        self.assertEqual(entry["args"][-2:], ["--client", "muse"])
        self.assertEqual(entry["args"][3], str((self.root / "vault").resolve()))
        self.assertFalse((self.root / "vault").exists())

    def test_muse_merge_preserves_other_settings_and_existing_servers(self):
        snippets = self.root / "snippets"
        generate_configs(snippets, self.root / "vault", "shared", clients=("muse",))
        config_home = self.root / "xdg"
        path = config_home / "muse/settings.json"
        path.parent.mkdir(parents=True)
        original = {
            "schema_version": 1,
            "model": "fixture",
            "mcp_servers": {"existing": {"transport": "stdio", "command": "fixture"}},
        }
        path.write_text(json.dumps(original))
        before = path.read_bytes()
        plans = prepare_connections(
            snippets, self.root / "home", clients=("muse",), xdg_config_home=config_home
        )
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(len(plans), 1)
        self.assertEqual(plans[0]["path"], path)
        merged = json.loads(plans[0]["new"])
        self.assertEqual(merged["model"], "fixture")
        self.assertEqual(merged["mcp_servers"]["existing"], original["mcp_servers"]["existing"])
        self.assertIn("local_memory_bridge", merged["mcp_servers"])
        path.write_text(json.dumps({"schema_version": 2}))
        with self.assertRaises(VaultError):
            prepare_connections(snippets, self.root / "home", clients=("muse",), xdg_config_home=config_home)
        self.assertEqual(json.loads(path.read_text()), {"schema_version": 2})

    def test_unknown_client_cannot_partially_write_snippets(self):
        output = self.root / "invalid"
        with self.assertRaises(VaultError):
            generate_configs(output, self.root / "vault", "shared", clients=("muse", "unknown"))
        self.assertFalse(output.exists())

    def test_muse_is_a_distinct_valid_mcp_client(self):
        with Vault(self.root / "vault", b"x" * 32) as vault:
            self.assertIsNotNone(build_server(vault, "shared", "muse"))

    def test_preview_script_selects_only_muse_without_writing_settings(self):
        snippets = self.root / "snippets"
        generate_configs(snippets, self.root / "vault", "shared", clients=("muse",))
        xdg = self.root / "xdg"
        result = subprocess.run(
            [
                sys.executable,
                str(Path(__file__).resolve().parents[1] / "scripts/connect_clients.py"),
                "--snippets",
                str(snippets),
                "--home",
                str(self.root / "home"),
                "--client",
                "muse",
                "--xdg-config-home",
                str(xdg),
            ],
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertFalse(data["applied"])
        self.assertEqual([x["client"] for x in data["changes"]], ["muse"])
        self.assertFalse(xdg.exists())

    @unittest.skipUnless(os.name == "nt", "DPAPI configuration backup")
    def test_muse_apply_and_rollback_restore_existing_configuration(self):
        snippets = self.root / "snippets"
        generate_configs(snippets, self.root / "vault", "shared", clients=("muse",))
        xdg = self.root / "xdg"
        path = xdg / "muse/settings.json"
        path.parent.mkdir(parents=True)
        original = b'{"schema_version":1,"fixture":"SYNTHETIC_MUSE_SETTING"}'
        path.write_bytes(original)
        plans = prepare_connections(snippets, self.root / "home", clients=("muse",), xdg_config_home=xdg)
        backups = apply_connections(plans, self.root / "backups")
        self.assertIn("local_memory_bridge", json.loads(path.read_text())["mcp_servers"])
        self.assertNotIn(b"SYNTHETIC_MUSE_SETTING", Path(backups[0]).read_bytes())
        rollback_connection(backups[0])
        self.assertEqual(path.read_bytes(), original)
