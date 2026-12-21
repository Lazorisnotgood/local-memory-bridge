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

If two current records supersede the same record with different outcomes,
`brief` labels both `CONFLICTING SUCCESSORS` and excludes them from active
instructions and derived non-goals. Identical outcomes do not conflict;
IDs, dates and clients are ignored when comparing outcomes. Conflict entries
and superseded history are ordered by ID.

Resolve a conflict by adding a record that supersedes both successors:

```bash
python3 lmb_repo.py add --kind decision --title "Use files after review" \
  --supersedes "dec:20260101-aaaaaa, dec:20260101-bbbbbb"
```

Use the actual IDs from your file. The `supersedes` metadata field accepts
the same comma-separated format; a single ID still works. `add` validates
every target before writing.

Then commit `.lmb/memory.md` (and `AGENTS.md`) with your code change —
that commit is what carries the memory to the next tool.

## Try the example

```bash
python3 lmb_repo.py --project-dir example brief
python3 lmb_repo.py --project-dir example search "session cache"
```

## Tests

```bash
python3 -m unittest discover -s tests -v
```

Tests cover init/overwrite refusal, add/parse roundtrip, append-only byte
stability, revisit-when enforcement, secret tripwire, active/superseded/
rejected partition, superseded labelling + superseder co-return,
cache~caching relaxed fallback, Arabic folding, brief sections, conflicting
successors in both merge orders, duplicate outcomes and explicit resolution.

## Warning

`.lmb/memory.md` is **plaintext in git history**. Never put secrets,
credentials, personal data, or customer data in it — that belongs in the
encrypted vault. `add` refuses obvious credential patterns unless
`--force`. For a sensitive repo, `init --private` gitignores `.lmb/`
(memory then stays local and will not reach cloud environments).
