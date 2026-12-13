"""Minimal MCP registration with encrypted backups and guarded rollback."""

import base64
import hashlib
import json
import os
from pathlib import Path
import tomllib
import uuid

from .errors import VaultError
from .keys import _dpapi, restrict_directory
from .config import selected_clients

NAME = "local_memory_bridge"


def _read(path):
    if path.is_symlink():
        raise VaultError("configuration_symlink_not_supported")
    if not path.exists():
        return None
    if path.stat().st_size > 8 * 1024 * 1024:
        raise VaultError("configuration_size_limit")
    return path.read_bytes()


def prepare_connections(snippets, home, *, clients=None, xdg_config_home=None):
    snippets, home = Path(snippets), Path(home)
    clients = selected_clients(clients)
    config_home = Path(xdg_config_home or os.environ.get("XDG_CONFIG_HOME") or home / ".config")
    if "muse" in clients and not config_home.is_absolute():
        raise VaultError("invalid_muse_config_home")
    targets = {
        "codex": home / ".codex/config.toml",
        "claude": home / ".claude.json",
        "antigravity": home / ".gemini/config/mcp_config.json",
        "muse": config_home / "muse/settings.json",
    }
    plans = []
    try:
        for client in clients:
            path = targets[client]
            old = _read(path)
            text = (old or b"").decode("utf-8-sig")
            is_toml = client == "codex"
            snippet = (snippets / (client + (".toml" if is_toml else ".json"))).read_text(encoding="utf8")
            original = (tomllib.loads(text) if is_toml else json.loads(text)) if text.strip() else {}
            addition = tomllib.loads(snippet) if is_toml else json.loads(snippet)
            if not isinstance(original, dict):
                raise VaultError("invalid_client_configuration")
            if client == "muse":
                if original.get("schema_version", 1) != 1:
                    raise VaultError("unsupported_muse_configuration")
                original.setdefault("schema_version", 1)
            key = "mcp_servers" if client in {"codex", "muse"} else "mcpServers"
            existing = original.get(key, {})
            if not isinstance(existing, dict):
                raise VaultError("invalid_mcp_configuration")
            if NAME in existing:
                if existing[NAME] != addition[key][NAME]:
                    raise VaultError("existing_server_configuration_conflict")
                continue
            if is_toml:
                new = text + "\n" + snippet
                tomllib.loads(new)
            else:
                original[key] = {**existing, NAME: addition[key][NAME]}
                new = json.dumps(original, ensure_ascii=False, indent=2) + "\n"
            encoded = new.encode("utf8")
            if old and old.startswith(b"\xef\xbb\xbf"):
                encoded = b"\xef\xbb\xbf" + encoded
            plans.append({"client": client, "path": path, "old": old, "new": encoded})
    except (ValueError, UnicodeError, KeyError, TypeError) as exc:
        raise VaultError("invalid_client_configuration") from exc
    return plans


def _atomic(path, data, expected):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(str(path) + ".lmb-new")
    try:
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError as exc:
        raise VaultError("configuration_temporary_file_exists") from exc
    try:
        with os.fdopen(fd, "wb") as stream:
            if os.name == "nt" and path.exists():
                import win32security

                descriptor = win32security.GetFileSecurity(str(path), win32security.DACL_SECURITY_INFORMATION)
                win32security.SetFileSecurity(
                    str(temporary), win32security.DACL_SECURITY_INFORMATION, descriptor
                )
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if _read(path) != expected:
            raise VaultError("configuration_changed")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def apply_connections(plans, backup_dir):
    if any(_read(p["path"]) != p["old"] for p in plans):
        raise VaultError("configuration_changed")
    backup_dir = Path(backup_dir)
    restrict_directory(backup_dir)
    backups = []
    for plan in plans:
        payload = {
            "path": str(plan["path"]),
            "existed": plan["old"] is not None,
            "old": base64.b64encode(plan["old"] or b"").decode(),
            "expected_new_sha256": hashlib.sha256(plan["new"]).hexdigest(),
        }
        backup = backup_dir / (plan["client"] + "-" + uuid.uuid4().hex + ".dpapi")
        with backup.open("xb") as stream:
            stream.write(_dpapi(json.dumps(payload).encode(), True))
        backups.append(str(backup))
    applied = []
    try:
        for plan, backup in zip(plans, backups):
            if _read(plan["path"]) != plan["old"]:
                raise VaultError("configuration_changed")
            _atomic(plan["path"], plan["new"], plan["old"])
            applied.append(backup)
    except BaseException:
        for backup in reversed(applied):
            rollback_connection(Path(backup))
        raise
    return backups


def rollback_connection(backup):
    payload = json.loads(_dpapi(Path(backup).read_bytes(), False))
    path = Path(payload["path"])
    current = _read(path)
    if current is None or hashlib.sha256(current).hexdigest() != payload["expected_new_sha256"]:
        raise VaultError("configuration_changed_since_install")
    if payload["existed"]:
        _atomic(path, base64.b64decode(payload["old"]), current)
    else:
        path.unlink()
