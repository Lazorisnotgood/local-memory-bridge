"""Preview/apply just this MCP entry; configs/credentials are never printed."""

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from local_memory_bridge.connections import prepare_connections, apply_connections, rollback_connection
from local_memory_bridge.errors import VaultError

parser = argparse.ArgumentParser()
parser.add_argument("--snippets", type=Path, default=Path("private/client-config"))
parser.add_argument("--home", type=Path, default=Path.home())
parser.add_argument("--backup-dir", type=Path, default=Path("private/config-backups"))
parser.add_argument("--client", choices=("codex", "claude", "antigravity", "muse"), action="append")
parser.add_argument("--xdg-config-home", type=Path)
group = parser.add_mutually_exclusive_group()
group.add_argument("--apply", action="store_true")
group.add_argument("--rollback", type=Path)
args = parser.parse_args()
try:
    if args.rollback:
        rollback_connection(args.rollback)
        result = {"rolled_back": True}
    else:
        plans = prepare_connections(
            args.snippets, args.home, clients=args.client, xdg_config_home=args.xdg_config_home
        )
        result = {
            "changes": [
                {
                    "client": p["client"],
                    "path": str(p["path"]),
                    "operation": "add_mcp_server",
                    "existing_settings_preserved": True,
                }
                for p in plans
            ],
            "applied": False,
        }
        if args.apply:
            result["encrypted_backups"] = apply_connections(plans, args.backup_dir)
            result["applied"] = True
    print(json.dumps(result, indent=2))
except (VaultError, OSError) as exc:
    print(json.dumps({"error": str(exc) if isinstance(exc, VaultError) else "filesystem_operation_failed"}))
    raise SystemExit(2)
