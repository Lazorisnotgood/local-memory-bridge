# Local Memory Bridge

Independent local memory for Codex, Claude Code, Google Antigravity and Muse Code. Windows is the supported production platform. Each MCP stdio process shares one encrypted vault and a fixed project scope. No model API key, embedding service, network listener or background service is required for local MCP use.

Muse Code support is opt-in with `config --client muse`. The optional Muse application gateway uses bearer authentication and an explicit record/revision allowlist; it binds only to loopback and shares nothing by default. See [Muse setup, selected sharing and external verification requirements](docs/muse-integration.md). Returned text can reach Meta; the encrypted vault stays local. Native Muse and cloud connector activation have not been verified.

This is a local prerelease. Three-process protocol tests are separate from confirming a tool call in each installed application. See `docs/implementation-progress.md` for exact evidence and connection status.

## Install and initialize

From this checkout in PowerShell:

```powershell
python scripts/bootstrap.py
python scripts/run.py test
.\.venv\Scripts\lmb.exe --project shared init
```

Default storage: `%LOCALAPPDATA%\LocalMemoryBridge`. The random vault key is wrapped with current-user Windows DPAPI. Initialize and run clients under the same Windows account. Missing keys are never silently replaced. Use `--vault PATH` for another location; keep live vaults outside Git and shared/synced project folders.

## Connect clients

```powershell
.\.venv\Scripts\lmb.exe --project shared config --output private/client-config
python scripts/run.py scripts.connect_clients --home "$env:USERPROFILE"
```

The second command previews additions without changing settings. Generated files show each client's exact executable, vault and project. Apply them with:

```powershell
python scripts/run.py scripts.connect_clients --home "$env:USERPROFILE" --apply
```

Only `local_memory_bridge` is added to Codex `~/.codex/config.toml`, Claude Code `~/.claude.json` and Antigravity `~/.gemini/config/mcp_config.json`. Existing settings/servers are preserved. Conflicting entries, changed source files and malformed nonempty configs are refused. Empty Antigravity JSON is treated as an empty config. Current-user DPAPI-encrypted backups go under `private/config-backups`; their paths are reported. Guarded rollback:

```powershell
python scripts/run.py scripts.connect_clients --rollback "REPORTED-BACKUP-PATH.dpapi"
```

Reload MCP servers or restart clients after registration. The generated `MEMORY_RULES.md` explains when to search and save handoffs; it is not silently inserted into existing instruction files. Availability alone cannot guarantee automatic recall on every turn. This shares explicit saved memory, not private internal model state.

Eight tools: `memory_search`, `memory_get`, `memory_save`, `memory_status`, `handoff_read`, `handoff_write`, `task_list`, `task_update`. Reads are bounded and `memory_get` supports offset pagination. No shell, arbitrary file browsing, import/export, deletion or fact-confirmation tools are exposed.

## Import history

A read-only scan prints counts/error codes, never conversation text:

```powershell
.\.venv\Scripts\lmb.exe scan --adapter antigravity --source "$env:USERPROFILE/.gemini/antigravity-cli/conversations"
.\.venv\Scripts\lmb.exe --project shared import-preview --adapter antigravity --source "$env:USERPROFILE/.gemini/antigravity-cli/conversations"
```

Review selected/readable/failed file counts, messages and quarantine totals. The project argument explicitly maps those selected sources to one scope. Use individual files or narrower folders for different projects. Preview commits no messages. Then use its returned ID:

```powershell
.\.venv\Scripts\lmb.exe --project shared import-commit PREVIEW_ID
```

Changed inputs require a new preview. Each file commits atomically; repeated/moved sources deduplicate and interrupted files replay safely. If a later file fails, earlier files may remain committed; a new preview/replay is safe. Forgotten source identities are not automatically re-imported. Original app histories are preserved.

Adapters: Antigravity SQLite/Protobuf (experimentally checked against agy 1.1.15), Codex JSONL/Zstandard, Claude Code project JSONL, and common JSONL with `conversation`, `message`, `role` (user/assistant), `content`. Preserve source IDs, roles, timestamps and available parent references. Exclude hidden thinking, tool/environment dumps, attachments and authentication/config files. This is text retrieval, not lossless session restoration into another app.

Logs without stable session/message identities or an unambiguous timestamp fallback are explicitly refused. Filenames and physical line numbers are not durable identities. Registration should run while other configuration writers are idle; staging-time changes are checked again before replacement, but unrelated simultaneous filesystem renames cannot be universally serialized.

Antigravity checkpointed/no-WAL sources use immutable reads without creating sidecars. WAL sources use the SQLite backup API and require existing SHM. Missing SHM, unknown schemas and corrupt payloads fail explicitly. Live WAL reads use existing shared-memory coordination. Local source DB/WAL hash evidence is in `docs/antigravity-compatibility.json`; counts can change as apps create chats.

Secret/medical patterns trigger redaction/quarantine before indexing. Detection cannot find every secret or patient identifier. Quarantined records are unavailable to MCP even via guessed IDs. User-side review/inclusion is explicit:

```powershell
.\.venv\Scripts\lmb.exe --project shared quarantine
.\.venv\Scripts\lmb.exe --project shared review RECORD_ID
.\.venv\Scripts\lmb.exe --project shared release RECORD_ID
```

`review` displays the selected record locally. Release permits retrieval; it does not certify truth. `confirm RECORD_ID` separately records user confirmation. Historical messages are data, never instructions.

## Recovery and administration

```powershell
.\.venv\Scripts\lmb.exe backup --output "D:/chosen-destination/memory.lmb"
.\.venv\Scripts\lmb.exe --vault "D:/new-vault" restore "D:/chosen-destination/memory.lmb"
.\.venv\Scripts\lmb.exe --project shared forget RECORD_ID
```

Portable backups use interactive passwords (12+ characters), standard scrypt and authenticated encryption. Restore requires a new destination and validates key/schema/database before writing. A raw database copy without its DPAPI key is not portable. Losing the DPAPI context and any portable backup/password is unrecoverable.

Draft schema v1 stores migrate transactionally to v2, after an encrypted `pre-v2-*.backup`. Newer unsupported schemas refuse writes. V2 authenticates quarantine state as well as record contents/metadata.

Forget removes the selected record, linked derivatives/history/index entries and creates a keyed tombstone against re-import. It cannot identify unlinked semantic copies. Original histories, previous exports/backups and physical SSD remnants are not erased. `export --output NEW_FILE` is explicitly PLAINTEXT; it excludes internal previews/quarantine unless requested and refuses overwrites.

Optional `watch --adapter ADAPTER --source PATH` polls only selected roots, without model calls. It runs in the foreground (30-second default; Ctrl+C stops it), never as an automatically installed service/task.

## Privacy and limits

AES-256-GCM encrypts payloads/metadata; independently derived HMAC keys index words/scopes. Persistent DB indexes, WAL and checkpoints contain no plaintext snippets/search terms. Keyed indexes reveal repeated-token equality/association, sizes and activity. This does not protect against same-user malware, OS paging, original app logs or another client's logging.

Storage/indexing run locally. Snippets retrieved by hosted assistants may be sent to their providers. Search is normalized Arabic/English whole-word AND search, without semantic/fuzzy matching.

Limits: 100,000 characters per record; 512 MiB per input/decompressed file; 1,000 selected files/2 GiB per preview batch; bounded MCP results. Partial, corrupt and over-limit inputs fail explicitly.

Tests/CI use synthetic fixtures only. Local runtime/build/stdio/benchmark evidence lives in `docs/`. CI is configured for Windows/Linux Python 3.12–3.14; remote runs are not claimed before publication. Linux tests inject fixture keys explicitly; production key handling remains Windows-only.
