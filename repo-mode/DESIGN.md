# Repo-native memory mode — design

Status: **prototype, local only.** Nothing here is in the Local Memory
Bridge repo or published. Built 2026-12-20.

## The problem in one sentence

You finish your Claude limit, switch to Codex — maybe in a cloud
environment that only has the repo — and the new tool does not know how
the project works, because the memory lives in an encrypted vault on
your machine that the cloud environment cannot reach.

## The idea in one sentence

Put a second, shared memory **inside the repo itself**, as one
human-readable Markdown file, so it travels with the code and any tool
that can see the working tree can read and extend it.

## Where the file lives: `.lmb/memory.md`

Chosen over a root `MEMORY.md`:

- Root files like `AGENTS.md` / `CLAUDE.md` / `MEMORY.md` are
  *instructions* that tools auto-load and humans hand-edit. This file is
  *data*: an append-only log written mostly by tools. Mixing the two
  invites people to "tidy up" the log and break its links.
- A namespaced dot-folder keeps the repo root clean, is easy to
  gitignore for the private variant (below), and leaves room for future
  siblings (e.g. an archived-memory file) without new root clutter.
- Downside, stated plainly: no tool auto-reads `.lmb/memory.md`. That is
  why `init --pointer` adds one line to `AGENTS.md` (which Codex reads)
  telling tools to read the memory first — same line works in
  `CLAUDE.md`. One pointer line is the whole integration cost for cloud
  tools; they need no MCP server, no account, no install.

## Format: append-only record blocks

```markdown
## [dec:20261215-58417a] Session caching: SQLite chosen, Redis rejected
- date: 2026-12-15
- client: codex
- kind: decision
- supersedes: note:20261214-62b1fd
- rejected: Redis
- revisit-when: session volume outgrows single-node SQLite
- non-goals: no new infrastructure services

Single clinic, single server. Caching stays in SQLite next to the bookings.

Options considered:
- Redis — extra service to deploy/monitor/back up/secure
- SQLite — single-node ceiling, zero new infra
```

Rules that make it work:

- **One record per block**, id = `kind-prefix:YYYYMMDD-6hex`
  (`dec`/`note`/`hand`/`rej`). Ids are stable references other records
  and handoffs can cite.
- **Append-only.** Old blocks are never edited or deleted. Changing a
  decision = appending a new record with `supersedes: <old id>`. This
  keeps git diffs to pure additions, so merge conflicts are rare; when
  two branches both append, the conflict is at end-of-file and resolving
  it is "keep both blocks" — no judgement call.
- **Status is derived, not stored.** A record named by someone's
  `supersedes:` is superseded; `kind: rejected` is the do-not-revive
  list; everything else is active. There are deliberately no physical
  Active/Rejected/Superseded sections in the file: maintaining them
  would mean moving blocks between sections, which rewrites old bytes
  and manufactures merge conflicts. Instead, the `brief` command renders
  those sections (from the merged-format design) on demand.
- **Decisions carry the merged-format shape**: options with tradeoffs,
  `rejected:`, `non-goals:`, and a mandatory `revisit-when:` whenever a
  decision rejects something — "do not revive" must say "until when".
  The prototype enforces this; a decision that rejects without a
  revisit condition is refused.
- **Hand-editable.** It is plain Markdown; a human can append a block by
  hand and the parser tolerates unknown meta keys and free-form bodies.
  No tool is required to read it — that is the point for cloud envs.

## How each tool reads and writes

- **Local tools with MCP (Claude Code, Codex, Antigravity):** the future
  integration is two MCP tools (`repo_memory_save` / `repo_memory_brief`)
  in the existing server writing/reading this file in the project folder.
  The prototype CLI (`lmb_repo.py`) is the same logic standalone.
- **Cloud environments (Claude Code web, Codex cloud, ChatGPT):** they
  clone the repo, so `.lmb/memory.md` is already there. The pointer line
  in `AGENTS.md`/`CLAUDE.md` tells them to read it (or run the brief if
  the script is vendored). To write, they append a block and commit it
  with their change — the decision lands in the same PR as the code it
  explains.
- **Humans:** read it on GitHub, append via CLI or by hand.

## Sync story: git is the sync

No server, no account, no new infrastructure. `git pull` before a
session gets the latest memory; committing `.lmb/memory.md` alongside
the code change publishes new decisions. Memory and code can never
drift into different versions of the truth, because they version
together. The cost: memory only syncs when someone commits and pushes —
a decision made in a session that never pushes is invisible elsewhere,
exactly like uncommitted code.

## Privacy: this file is plaintext. Act like it.

- Anyone with repo access can read it, forever — git history keeps it
  even after deletion. In a public repo, the whole internet can.
- **Never put in it:** secrets, API keys, tokens, passwords, personal
  data, customer/patient data, private URLs with credentials, anything
  you would not paste into a public PR description.
- The prototype has a secret tripwire: `add` refuses text matching
  obvious credential patterns (private-key headers, `sk-…`, `ghp_…`,
  `api_key = …`, etc.) unless `--force`. It is a seatbelt, not a
  guarantee — it will miss things.
- **Private variant:** `init --private` gitignores `.lmb/`. The memory
  then stays on one machine — which defeats the cloud purpose, but is
  the right choice for a repo whose decisions themselves are sensitive.
  It is a per-project choice, made once, explicitly.

## Coexistence with the encrypted vault

Two memories, two jobs — neither replaces the other:

| | Encrypted vault (existing) | Repo file (this mode) |
|---|---|---|
| Where | user's machine, DPAPI/env-key encrypted | inside the repo, plaintext |
| Reachable from cloud envs | no | yes |
| Contents | private/full: personal notes, sensitive context, anything | shared project context: decisions, rejections, handoffs |
| Audience | the user + their local tools | every tool and human with repo access |
| Sync | none (local) | git |

Rule of thumb for where a record goes: **if it would leak or embarrass
in a public PR, vault only. If the next tool — any tool, anywhere —
needs it to not re-ask or re-propose, repo file.** A future MCP save
could write to both (full record to vault, sanitised decision to repo),
but the prototype keeps them separate and manual.

## The two known core breaks, fixed in this mode

- **Superseded records unlabelled:** search labels superseded hits,
  ranks them below active ones, and always co-returns the superseding
  record — a stale suggestion can never surface alone. The brief lists
  superseded records under "history — do not follow".
- **Whole-word search misses cache/caching:** strict whole-word AND
  first (Arabic folding included: «المدرسه» finds «المدرسة»), then a
  clearly-labelled relaxed fallback with shared-stem tolerance
  (cache ~ caching) only when strict finds nothing.

## Honest limits

- **Plaintext, forever.** See privacy above. This mode trades the
  vault's confidentiality for reachability; that trade is the design,
  not an oversight, and it is wrong for sensitive projects.
- **Tools must be told.** Without the pointer line (or MCP wiring), a
  cloud tool will not spontaneously read `.lmb/memory.md`. And even with
  it, a tool can ignore instructions — nothing forces compliance.
- **Sync is only as good as git discipline.** Unpushed memory does not
  exist for anyone else. Long-lived branches carry stale memory.
- **The file grows forever.** Append-only means no compaction yet. The
  brief caps what a session must read, but a years-old project will
  eventually want an archive step (move superseded blocks to
  `.lmb/archive.md`, keep ids resolvable). Not built.
- **No access control or authorship proof.** `client:` is a claim, not a
  signature; anyone with write access can append anything, including a
  fake "decision". Git history at least shows who committed it.
- **Merge conflicts are rare, not impossible.** Two branches appending
  at EOF can still conflict; resolution is mechanical (keep both) but a
  human or tool must do it.
- **Prototype scope:** standalone CLI only. No MCP tools, no GUI view,
  no vault mirroring, no Windows end-to-end test yet.
