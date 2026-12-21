# Local Memory Bridge — repo mode (prototype)

A memory file that lives **inside your project repo**
(`.lmb/memory.md`), so it travels with the code and stays reachable from
cloud environments (Claude Code web, Codex cloud) where the encrypted
Local Memory Bridge vault cannot go. Finish your Claude limit, switch to
Codex anywhere, and it already knows the project's decisions — including
what was rejected and why.

Design rationale, privacy warning, and honest limits: [DESIGN.md](DESIGN.md).
Filled example: [example/.lmb/memory.md](example/.lmb/memory.md).

Stdlib-only Python 3.10+. No install, no account, no server. Git is the sync.

## Run it

From this folder, against any project folder:

```bash
# 1. Create the memory file + pointer line in AGENTS.md so cloud tools find it
python3 lmb_repo.py --project-dir /path/to/project init --pointer

# 2. Record a decision (rejections require a revisit condition)
python3 lmb_repo.py --project-dir /path/to/project add \
  --kind decision --client claude \
  --title "Session caching: SQLite chosen, Redis rejected" \
  --body "Single server; caching stays in SQLite." \
  --rejected Redis \
  --revisit-when "session volume outgrows single-node SQLite" \
  --option "Redis — extra service to deploy/monitor/back up/secure" \
  --option "SQLite — single-node ceiling, zero new infra"

# 3. Record a rejection / note / handoff
python3 lmb_repo.py --project-dir /path/to/project add \
  --kind rejected --client codex \
  --title "Rejected: native mobile app for v1" \
  --body "Web-first; patients book from phone browsers." \
  --revisit-when "repeat-booking rate justifies an app"

# 4. Session-start brief for a fresh AI tool
python3 lmb_repo.py --project-dir /path/to/project brief

# 5. Search (Arabic-aware; superseded hits labelled, never shown alone)
python3 lmb_repo.py --project-dir /path/to/project search "session cache"
python3 lmb_repo.py --project-dir /path/to/project search "المدرسه"

# 6. List active / rejected / superseded
python3 lmb_repo.py --project-dir /path/to/project list
```

On Windows, replace `python3` with `py -3`. `--project-dir` defaults to
the current folder, so inside a project you can drop it.

Then commit `.lmb/memory.md` (and `AGENTS.md`) with your code change —
that commit is what carries the memory to the next tool.

## Try the example

```bash
python3 lmb_repo.py --project-dir example brief
python3 lmb_repo.py --project-dir example search "session cache"
```

## Optional MCP server

`lmb_repo.py` stays stdlib-only. If you have the project's `.venv` (with the `mcp` package installed), `lmb_repo_mcp.py` exposes `.lmb/memory.md` over stdio MCP so Claude Code, Codex, or Antigravity can read and append records directly:

```bash
../.venv/bin/python lmb_repo_mcp.py --project-dir /path/to/project --client claude
```

Example MCP client config (synthetic path; use `--client codex` or `--client antigravity` for other clients):

```json
{
  "mcpServers": {
    "lmb-repo": {
      "command": "/path/to/local-memory-bridge/.venv/bin/python",
      "args": [
        "/path/to/local-memory-bridge/repo-mode/lmb_repo_mcp.py",
        "--project-dir", "/path/to/project",
        "--client", "claude"
      ]
    }
  }
}
```

Tools exposed (fixed to the startup `--project-dir`, no caller-chosen paths):

- `repo_memory_brief` — read-only session-start brief rendering Active decisions, Rejected (do not revive), Non-goals, Latest handoff, Recent notes, and Superseded sections via `MemoryFile.brief()`.
- `repo_memory_save` — appends a record to `.lmb/memory.md` via `MemoryFile.add_record()`. For `kind="decision"`, requires the merged-format fields (`options`, `rejected`, `non_goals`, `revisit_when`); for `kind="rejected"`, requires `revisit_when`. Enforces the secret tripwire with no `--force` bypass.

MCP limitations:

- Requires the optional `mcp` dependency (`lmb_repo.py` itself still needs only Python stdlib).
- Requires `.lmb/memory.md` to be initialized first with `lmb_repo.py init` (explicit opt-in; MCP tools never silently create `.lmb/`).
- Refuses symlinked project directories, `.lmb` directories, and `.lmb/memory.md` files, and never writes outside the fixed startup directory.
- Same plaintext-in-git and append-only limits as the CLI; does not mirror into the encrypted vault.

## Tests

Stdlib-only tests (skips MCP tests if `mcp` is not installed):

```bash
python3 -m unittest discover -s tests -v
```

Full suite including stdio MCP protocol and CLI interop tests (from the repo root):

```bash
.venv/bin/python -m unittest discover -s repo-mode/tests -v
```

Covers init/overwrite refusal, add/parse roundtrip, append-only byte stability,
merged-format & revisit-when enforcement, secret tripwire (including metadata),
metadata/header injection and symlink refusal, active/superseded/rejected
partition, superseded labelling + superseder co-return, cache~caching relaxed
fallback, Arabic folding, brief sections, example fixture compatibility, and
live stdio MCP protocol roundtrips.

## Warning

`.lmb/memory.md` is **plaintext in git history**. Never put secrets,
credentials, personal data, or customer data in it — that belongs in the
encrypted vault. `add` refuses obvious credential patterns unless
`--force`. For a sensitive repo, `init --private` gitignores `.lmb/`
(memory then stays local and will not reach cloud environments).
