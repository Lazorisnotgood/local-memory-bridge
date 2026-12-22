#!/usr/bin/env python3
"""Repo-native memory for Local Memory Bridge (prototype).

One human-readable Markdown file inside the project repo
(``.lmb/memory.md``) that travels with the code, so any AI tool that can
see the working tree -- local Claude Code / Codex / Antigravity, or a
cloud environment that only has the repo -- can read and extend the same
project memory. Git commit/push/pull is the sync.

The file is an append-only log of record blocks. Status is *derived*,
never stored by moving blocks around:

- a record named by another record's ``supersedes:`` line is superseded;
- ``kind: rejected`` records are the "do not revive" list;
- everything else is active.

Stdlib only. This is a prototype: it does not touch the encrypted vault
and does not talk to any MCP server.
"""

from __future__ import annotations

import argparse
import re
import sys
import unicodedata
import uuid
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

MEMORY_REL_PATH = Path(".lmb") / "memory.md"
KINDS = ("decision", "note", "handoff", "rejected")
KIND_PREFIX = {"decision": "dec", "note": "note", "handoff": "hand", "rejected": "rej"}

HEADER_RE = re.compile(r"^## \[([a-z]+:\d{8}-[0-9a-f]{6})\] (.+?)\s*$", re.MULTILINE)
META_RE = re.compile(r"^- ([a-z][a-z0-9-]*): (.*)$")

# Obvious-secret tripwires. The repo file is plaintext and git history is
# forever, so refuse to write things that look like credentials. This is
# a seatbelt, not a guarantee -- it will miss secrets and may rarely
# false-positive (use --force after eyeballing).
SECRET_PATTERNS = [
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/-]{10,}"),
    re.compile(r"(?i)\b(password|passwd|api[_-]?key|secret|token)\s*[:=]\s*\S{6,}"),
]


def _clean_single_line(name: str, value: str | None) -> str | None:
    if value is None:
        return None
    if "\n" in value or "\r" in value or "\x00" in value:
        raise ValueError(f"{name} must be a single line")
    cleaned = value.strip()
    return cleaned or None


# ---------------------------------------------------------------------------
# Text folding for search. Mirrors the core/GUI behaviour: case and
# diacritic folding plus the Arabic alef / alef-maqsura / ta-marbuta
# spellings, so «المدرسه» finds «المدرسة».
# ---------------------------------------------------------------------------
def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).casefold()
    text = "".join(c for c in text if not unicodedata.combining(c) and c != "ـ")
    return text.translate(str.maketrans("أإآىة", "ااايه"))


def tokens(text: str) -> list[str]:
    return re.findall(r"[^\W_]+(?:_[^\W_]+)*", normalize(text), flags=re.UNICODE)


def _term_matches(term: str, word: str) -> bool:
    """Exact match, or shared-stem tolerance (cache ~ caching)."""
    if term == word:
        return True
    if len(term) < 4 or len(word) < 4:
        return False
    common = 0
    for a, b in zip(term, word):
        if a != b:
            break
        common += 1
    return common >= 4 and common >= min(len(term), len(word)) - 1


# ---------------------------------------------------------------------------
# Record model
# ---------------------------------------------------------------------------
@dataclass
class Record:
    id: str
    title: str
    kind: str
    date: str
    client: str = "unknown"
    supersedes: str | None = None
    meta: dict[str, str] = field(default_factory=dict)
    body: str = ""

    @property
    def searchable(self) -> str:
        meta_text = " ".join(self.meta.values())
        return f"{self.title}\n{meta_text}\n{self.body}"


def parse_records(text: str) -> list[Record]:
    """Parse record blocks out of memory-file text. Tolerant by design:
    anything before the first block is the file header and is ignored,
    unknown meta keys are kept, hand-edited blocks still parse."""
    matches = list(HEADER_RE.finditer(text))
    records: list[Record] = []
    for i, m in enumerate(matches):
        start = m.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        chunk = text[start:end].strip("\r\n")
        lines = chunk.splitlines()
        meta: dict[str, str] = {}
        idx = 0
        while idx < len(lines):
            mm = META_RE.match(lines[idx])
            if not mm:
                break
            meta[mm.group(1)] = mm.group(2).strip()
            idx += 1
        body = "\n".join(lines[idx:]).strip()
        kind = meta.pop("kind", "note")
        records.append(
            Record(
                id=m.group(1),
                title=m.group(2).strip(),
                kind=kind if kind in KINDS else "note",
                date=meta.pop("date", ""),
                client=meta.pop("client", "unknown"),
                supersedes=meta.pop("supersedes", None) or None,
                meta=meta,
                body=body,
            )
        )
    return records


def render_record(rec: Record) -> str:
    lines = [f"## [{rec.id}] {rec.title}", f"- date: {rec.date}",
             f"- client: {rec.client}", f"- kind: {rec.kind}"]
    if rec.supersedes:
        lines.append(f"- supersedes: {rec.supersedes}")
    for key in ("rejected", "revisit-when", "non-goals"):
        if rec.meta.get(key):
            lines.append(f"- {key}: {rec.meta[key]}")
    for key, value in rec.meta.items():
        if key not in ("rejected", "revisit-when", "non-goals"):
            lines.append(f"- {key}: {value}")
    lines.append("")
    if rec.body:
        lines.append(rec.body)
    return "\n".join(lines) + "\n"


HEADER_TEMPLATE = """# Project memory — {project}

Shared memory for AI tools working on this project (Local Memory Bridge,
repo mode). If you are an AI tool starting a session here: read this file
first, follow the active decisions, do not revive rejected ideas, and
append a record when you make a decision, reject an approach, or hand off.

Format: append-only record blocks. Never edit or delete an old block;
to change a decision, append a new record with a `supersedes:` line
pointing at the old record's id. `kind: rejected` records are ideas that
were considered and dropped — do not re-propose them unless their
`revisit-when:` condition is met.

WARNING — this file is plaintext and travels with the repo, including
git history. Never put secrets, credentials, tokens, personal data, or
customer data here. Private memory belongs in the encrypted Local
Memory Bridge vault, not in this file.

---
"""


class MemoryFile:
    def __init__(self, project_dir: str | Path):
        self.project_dir = Path(project_dir)
        self.path = self.project_dir / MEMORY_REL_PATH

    # -- lifecycle ---------------------------------------------------------
    def _check_safe_path(self) -> None:
        if self.project_dir.is_symlink():
            raise ValueError("project directory must not be a symlink")
        root = self.project_dir.resolve()
        lmb_dir = self.project_dir / MEMORY_REL_PATH.parent
        if lmb_dir.is_symlink():
            raise ValueError(".lmb directory must not be a symlink")
        if lmb_dir.exists():
            if not lmb_dir.is_dir():
                raise ValueError(".lmb must be a directory")
            if not lmb_dir.resolve().is_relative_to(root):
                raise ValueError(".lmb directory resolves outside project directory")
        if self.path.is_symlink():
            raise ValueError(".lmb/memory.md must not be a symlink")
        if self.path.exists():
            if not self.path.is_file():
                raise ValueError(".lmb/memory.md must be a regular file")
            if not self.path.resolve().is_relative_to(root):
                raise ValueError(".lmb/memory.md resolves outside project directory")

    def exists(self) -> bool:
        return self.path.is_file() and not self.path.is_symlink()

    def init(self, project_name: str | None = None, force: bool = False) -> Path:
        self._check_safe_path()
        if self.exists() and not force:
            raise FileExistsError(f"{self.path} already exists (use --force to overwrite)")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._check_safe_path()
        name = project_name or self.project_dir.resolve().name
        self.path.write_text(HEADER_TEMPLATE.format(project=name), encoding="utf-8")
        return self.path

    def load(self) -> list[Record]:
        self._check_safe_path()
        if not self.exists():
            raise FileNotFoundError(
                f"no memory file at {self.path} — run `init` first")
        return parse_records(self.path.read_text(encoding="utf-8"))

    def project_name(self) -> str:
        self._check_safe_path()
        if self.exists():
            first = self.path.read_text(encoding="utf-8").splitlines()[:1]
            if first:
                m = re.match(r"# Project memory — (.+)", first[0])
                if m:
                    return m.group(1).strip()
        return self.project_dir.resolve().name

    # -- derived status ------------------------------------------------------
    @staticmethod
    def supersedes_targets(value: str | None) -> list[str]:
        return [target.strip() for target in value.split(",")] if value else []

    @staticmethod
    def successor_edges(records: list[Record]) -> dict[str, list[str]]:
        """Retain every successor, ordered by ID for reproducible briefs."""
        edges: dict[str, set[str]] = {}
        for r in records:
            for target in MemoryFile.supersedes_targets(r.supersedes):
                if target.strip():
                    edges.setdefault(target.strip(), set()).add(r.id)
        return {target: sorted(ids) for target, ids in edges.items()}

    @staticmethod
    def superseded_by(records: list[Record]) -> dict[str, str]:
        """old id -> id of the record that supersedes it."""
        return {target: ", ".join(ids)
                for target, ids in MemoryFile.successor_edges(records).items()}

    @classmethod
    def partition(cls, records: list[Record]):
        """(active, superseded, rejected). Rejected records that were later
        superseded count as superseded, not rejected."""
        sup = cls.successor_edges(records)
        active, superseded, rejected = [], [], []
        for r in records:
            if r.id in sup:
                superseded.append(r)
            elif r.kind == "rejected":
                rejected.append(r)
            else:
                active.append(r)
        return active, superseded, rejected

    # -- writing -------------------------------------------------------------
    def add_record(
        self,
        kind: str,
        title: str,
        body: str = "",
        client: str = "unknown",
        supersedes: str | None = None,
        rejected: str | None = None,
        revisit_when: str | None = None,
        non_goals: str | None = None,
        options: list[str] | None = None,
        on: date | None = None,
        force: bool = False,
    ) -> Record:
        if kind not in KINDS:
            raise ValueError(f"kind must be one of {KINDS}, got {kind!r}")
        title = " ".join(title.split())
        if not title:
            raise ValueError("title is required")
        client = _clean_single_line("client", client) or "unknown"
        supersedes = _clean_single_line("supersedes", supersedes)
        rejected = _clean_single_line("rejected", rejected)
        revisit_when = _clean_single_line("revisit-when", revisit_when)
        non_goals = _clean_single_line("non-goals", non_goals)
        clean_options: list[str] | None = None
        if options is not None:
            clean_options = []
            for option in options:
                cleaned = _clean_single_line("option", option)
                if not cleaned:
                    raise ValueError("options must not contain empty entries")
                clean_options.append(cleaned)
        if "\x00" in body:
            raise ValueError("body must not contain NUL bytes")
        if kind == "decision" and rejected and not revisit_when:
            raise ValueError(
                "a decision that rejects an option needs --revisit-when "
                "('do not revive' must say 'until when')")
        full_body = body.strip()
        if clean_options:
            opt_lines = "\n".join(f"- {o}" for o in clean_options)
            full_body = (full_body + "\n\nOptions considered:\n" + opt_lines).strip()
        if HEADER_RE.search(full_body):
            raise ValueError("body must not contain a record header line")
        if not force:
            checked = [
                title,
                full_body,
                client,
                rejected or "",
                revisit_when or "",
                non_goals or "",
            ]
            hits = [p.pattern for p in SECRET_PATTERNS if any(p.search(val) for val in checked)]
            if hits:
                raise ValueError(
                    "refusing to write: text looks like it contains a secret "
                    f"(matched {hits[0]!r}). This file is plaintext in git. "
                    "Remove the secret, or pass --force if it is a false alarm.")
        records = self.load()
        known_ids = {r.id for r in records}
        for target in self.supersedes_targets(supersedes):
            if target not in known_ids:
                raise ValueError(f"supersedes target {target!r} not found in memory file")
        day = on or date.today()
        while True:
            rid = f"{KIND_PREFIX[kind]}:{day:%Y%m%d}-{uuid.uuid4().hex[:6]}"
            if rid not in known_ids:
                break
        meta = {}
        if rejected:
            meta["rejected"] = rejected
        if revisit_when:
            meta["revisit-when"] = revisit_when
        if non_goals:
            meta["non-goals"] = non_goals
        rec = Record(id=rid, title=title, kind=kind, date=day.isoformat(),
                     client=client, supersedes=supersedes, meta=meta, body=full_body)
        # Append-only: existing bytes are never rewritten, which keeps git
        # diffs small and merge conflicts rare and trivial to resolve.
        self._check_safe_path()
        raw_existing = self.path.read_text(encoding="utf-8")
        prefix = "\n" if not raw_existing or raw_existing.endswith("\n") else "\n\n"
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(prefix + render_record(rec))
        return rec

    # -- reading -------------------------------------------------------------
    def search(self, query: str, limit: int = 20) -> dict:
        """Strict whole-word AND search; relaxed stem-tolerant OR fallback
        only when strict finds nothing. Superseded hits are labelled and
        their superseding record is always co-returned, so a stale
        suggestion can never surface without the decision that replaced it."""
        records = self.load()
        edges = self.successor_edges(records)
        sup = {target: ", ".join(ids) for target, ids in edges.items()}
        by_id = {r.id: r for r in records}
        q_terms = tokens(query)
        if not q_terms:
            return {"mode": "strict", "results": []}

        def annotate(rec: Record, matched: int) -> dict:
            return {"record": rec, "matched_terms": matched,
                    "superseded_by": sup.get(rec.id)}

        strict = []
        for r in records:
            words = set(tokens(r.searchable))
            if all(t in words for t in q_terms):
                strict.append(annotate(r, len(q_terms)))
        mode, results = "strict", strict
        if not strict:
            relaxed = []
            for r in records:
                words = tokens(r.searchable)
                matched = sum(1 for t in q_terms
                              if any(_term_matches(t, w) for w in words))
                if matched:
                    relaxed.append(annotate(r, matched))
            relaxed.sort(key=lambda x: -x["matched_terms"])
            mode, results = "relaxed", relaxed

        # Co-return superseding records that did not themselves match.
        seen = {x["record"].id for x in results}
        extra = []
        for x in results:
            for newer in edges.get(x["record"].id, []):
                if newer not in seen and newer in by_id:
                    extra.append(annotate(by_id[newer], 0))
                    seen.add(newer)
        results = (results + extra)[:limit]
        # Active records rank above superseded ones.
        results.sort(key=lambda x: x["superseded_by"] is not None)
        return {"mode": mode, "results": results}

    def brief(self, max_notes: int = 5) -> str:
        """Compact session-start brief: what a fresh AI tool must know."""
        records = self.load()
        sup = self.successor_edges(records)
        active, superseded, rejected = self.partition(records)
        current = {r.id: r for r in active + rejected}
        by_id = {r.id: r for r in records}
        conflicts: dict[str, set[str]] = {}
        for target, ids in sup.items():
            successors = [by_id[rid] for rid in ids if rid in by_id]
            outcomes = {(r.kind, r.title, r.body, tuple(sorted(r.meta.items())))
                        for r in successors}
            if len(outcomes) > 1:
                # A replacement of one branch does not resolve its siblings.
                # Walk iteratively: merged files need not be chronological,
                # and long histories must not depend on Python's stack limit.
                pending = list(ids)
                seen: set[str] = set()
                leaves: set[str] = set()
                while pending:
                    rid = pending.pop()
                    if rid in seen:
                        continue
                    seen.add(rid)
                    if rid in current:
                        leaves.add(rid)
                    else:
                        pending.extend(sup.get(rid, []))
                if len(leaves) > 1:
                    for rid in leaves:
                        conflicts.setdefault(rid, set()).add(target)
        active = [r for r in active if r.id not in conflicts]
        rejected = [r for r in rejected if r.id not in conflicts]
        out = [f"# Project brief — {self.project_name()}",
               f"From .lmb/memory.md ({len(records)} records). "
               "Follow active decisions; do not revive rejected ideas.", ""]

        if conflicts:
            out.append("## Conflicting successors (resolve before following)")
            for rid in sorted(conflicts):
                targets = ", ".join(f"[{target}]" for target in sorted(conflicts[rid]))
                out.append(f"- [{rid}] CONFLICTING SUCCESSORS: {current[rid].title} "
                           f"(supersedes {targets})")
            out.append("")

        decisions = [r for r in active if r.kind == "decision"]
        out.append("## Active decisions")
        if decisions:
            for r in decisions:
                line = f"- [{r.id}] {r.title}"
                if r.meta.get("revisit-when"):
                    line += f" (revisit when: {r.meta['revisit-when']})"
                out.append(line)
        else:
            out.append("- (none yet)")
        out.append("")

        out.append("## Rejected (do not revive)")
        if rejected:
            for r in rejected:
                first = r.body.splitlines()[0] if r.body else ""
                line = f"- [{r.id}] {r.title}"
                if first:
                    line += f" — {first}"
                if r.meta.get("revisit-when"):
                    line += f" (revisit only when: {r.meta['revisit-when']})"
                out.append(line)
        else:
            out.append("- (none)")
        out.append("")

        non_goals = [r.meta["non-goals"] for r in decisions if r.meta.get("non-goals")]
        if non_goals:
            out.append("## Non-goals")
            out += [f"- {g}" for g in non_goals]
            out.append("")

        handoffs = [r for r in active if r.kind == "handoff"]
        out.append("## Latest handoff")
        if handoffs:
            latest = handoffs[-1]
            out.append(f"[{latest.id}] {latest.title} ({latest.date}, {latest.client})")
            if latest.body:
                out.append(latest.body)
        else:
            out.append("(no handoff recorded)")
        out.append("")

        notes = [r for r in active if r.kind == "note"][-max_notes:]
        if notes:
            out.append("## Recent notes")
            out += [f"- [{r.id}] {r.title}" for r in notes]
            out.append("")

        if superseded:
            out.append("## Superseded (history — do not follow)")
            for r in sorted(superseded, key=lambda r: r.id):
                successors = ", ".join(f"[{rid}]" for rid in sup[r.id])
                out.append(f"- [{r.id}] {r.title} -> superseded by {successors}")
            out.append("")
        return "\n".join(out).rstrip() + "\n"


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _fmt_result(x: dict) -> str:
    r = x["record"]
    tag = f" [SUPERSEDED by {x['superseded_by']}]" if x["superseded_by"] else ""
    first = r.body.splitlines()[0] if r.body else ""
    return f"[{r.id}] ({r.kind}, {r.date}, {r.client}) {r.title}{tag}\n    {first}"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="lmb_repo", description=__doc__.splitlines()[0])
    p.add_argument("--project-dir", default=".", help="project folder (default: cwd)")
    sub = p.add_subparsers(dest="cmd", required=True)

    pi = sub.add_parser("init", help="create .lmb/memory.md in the project")
    pi.add_argument("--name", help="project name for the header")
    pi.add_argument("--force", action="store_true", help="overwrite existing file")
    pi.add_argument("--private", action="store_true",
                    help="also gitignore .lmb/ (then it will NOT travel to cloud envs)")
    pi.add_argument("--pointer", nargs="?", const="AGENTS.md", metavar="FILE",
                    help="append a 'read .lmb/memory.md first' line to FILE "
                         "(default AGENTS.md) so cloud tools find the memory")

    pa = sub.add_parser("add", help="append a record")
    pa.add_argument("--kind", choices=KINDS, default="note")
    pa.add_argument("--title", required=True)
    pa.add_argument("--body", default="", help="record body ('-' reads stdin)")
    pa.add_argument("--client", default="unknown",
                    help="who is writing: claude, codex, antigravity, human, ...")
    pa.add_argument("--supersedes", metavar="ID[,ID...]",
                    help="existing record ID(s), separated by commas")
    pa.add_argument("--rejected", help="option(s) this decision rejects")
    pa.add_argument("--revisit-when", help="condition to revisit a rejection")
    pa.add_argument("--non-goals")
    pa.add_argument("--option", action="append", dest="options",
                    help="'Name — tradeoff', repeatable")
    pa.add_argument("--force", action="store_true",
                    help="write even if the secret tripwire fires")

    ps = sub.add_parser("search", help="search records (Arabic-aware)")
    ps.add_argument("query")
    ps.add_argument("--limit", type=int, default=20)

    pl = sub.add_parser("list", help="list active / superseded / rejected")
    pl.add_argument("--all", action="store_true")

    sub.add_parser("brief", help="print the session-start project brief")

    args = p.parse_args(argv)
    mem = MemoryFile(args.project_dir)
    try:
        if args.cmd == "init":
            path = mem.init(project_name=args.name, force=args.force)
            print(f"created {path}")
            if args.private:
                gi = Path(args.project_dir) / ".gitignore"
                existing = gi.read_text(encoding="utf-8") if gi.exists() else ""
                if ".lmb/" not in existing.splitlines():
                    with gi.open("a", encoding="utf-8") as fh:
                        fh.write("\n.lmb/\n")
                print("added .lmb/ to .gitignore — memory stays on this machine "
                      "and will NOT reach cloud environments")
            if args.pointer:
                target = Path(args.project_dir) / args.pointer
                line = ("Project memory: read `.lmb/memory.md` before starting "
                        "work, follow its active decisions, do not revive "
                        "rejected ideas, and append a record for new "
                        "decisions/handoffs.")
                existing = target.read_text(encoding="utf-8") if target.exists() else ""
                if ".lmb/memory.md" not in existing:
                    with target.open("a", encoding="utf-8") as fh:
                        fh.write(("\n" if existing else "") + line + "\n")
                    print(f"pointer added to {target}")
                else:
                    print(f"{target} already points at .lmb/memory.md")
            else:
                print("tip: add this line to AGENTS.md / CLAUDE.md so cloud "
                      "tools find it:\n  Project memory: read `.lmb/memory.md` "
                      "before starting work.")
        elif args.cmd == "add":
            body = sys.stdin.read() if args.body == "-" else args.body
            rec = mem.add_record(
                kind=args.kind, title=args.title, body=body, client=args.client,
                supersedes=args.supersedes, rejected=args.rejected,
                revisit_when=args.revisit_when, non_goals=args.non_goals,
                options=args.options, force=args.force)
            print(f"added [{rec.id}] {rec.title}")
            print("remember: commit .lmb/memory.md with your change so the "
                  "memory travels with the code")
        elif args.cmd == "search":
            out = mem.search(args.query, limit=args.limit)
            print(f"mode: {out['mode']}, {len(out['results'])} result(s)")
            for x in out["results"]:
                print(_fmt_result(x))
        elif args.cmd == "list":
            active, superseded, rejected = mem.partition(mem.load())
            for label, group in (("ACTIVE", active), ("REJECTED (do not revive)", rejected),
                                 ("SUPERSEDED", superseded)):
                if group or args.all:
                    print(f"== {label} ({len(group)})")
                    for r in group:
                        print(f"[{r.id}] ({r.kind}, {r.date}, {r.client}) {r.title}")
        elif args.cmd == "brief":
            print(mem.brief(), end="")
    except (FileExistsError, FileNotFoundError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
