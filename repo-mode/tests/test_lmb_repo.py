"""Tests for the repo-native memory prototype. Run from the parent folder:

    python3 -m unittest discover -s tests -v
"""

import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from lmb_repo import MemoryFile  # noqa: E402


class RepoMemoryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.mem = MemoryFile(self.tmp.name)
        self.mem.init(project_name="clinic-booking")

    def tearDown(self):
        self.tmp.cleanup()

    def seed_redis_story(self):
        """The exact scenario that broke the vault format: an old Redis
        suggestion, later replaced by a SQLite decision rejecting Redis."""
        old = self.mem.add_record(
            kind="note", client="claude", on=date(2026, 12, 18),
            title="Use Redis for the session cache",
            body="Redis would handle session cache lookups fast.")
        dec = self.mem.add_record(
            kind="decision", client="codex", on=date(2026, 12, 20),
            title="Session caching: SQLite chosen, Redis rejected",
            body="Single-node deployment; caching stays in SQLite.",
            supersedes=old.id, rejected="Redis",
            revisit_when="session volume outgrows single-node SQLite",
            non_goals="no new infrastructure services",
            options=["Redis — extra service to deploy/monitor/back up/secure",
                     "SQLite — single-node ceiling, zero new infra"])
        return old, dec

    # -- init / add / parse ------------------------------------------------
    def test_init_refuses_overwrite(self):
        with self.assertRaises(FileExistsError):
            self.mem.init()

    def test_add_parse_roundtrip_with_meta(self):
        old, dec = self.seed_redis_story()
        records = self.mem.load()
        self.assertEqual([r.id for r in records], [old.id, dec.id])
        loaded = records[1]
        self.assertEqual(loaded.kind, "decision")
        self.assertEqual(loaded.client, "codex")
        self.assertEqual(loaded.supersedes, old.id)
        self.assertEqual(loaded.meta["rejected"], "Redis")
        self.assertEqual(loaded.meta["revisit-when"],
                         "session volume outgrows single-node SQLite")
        self.assertIn("Options considered:", loaded.body)

    def test_append_only_existing_bytes_unchanged(self):
        self.seed_redis_story()
        before = self.mem.path.read_bytes()
        self.mem.add_record(kind="note", title="Later note", body="x")
        after = self.mem.path.read_bytes()
        self.assertTrue(after.startswith(before))

    def test_decision_rejecting_needs_revisit_when(self):
        with self.assertRaises(ValueError):
            self.mem.add_record(kind="decision", title="Drop X",
                                rejected="X")

    def test_supersedes_unknown_id_rejected(self):
        with self.assertRaises(ValueError):
            self.mem.add_record(kind="note", title="t",
                                supersedes="note:20260101-000000")

    def test_secret_tripwire(self):
        with self.assertRaises(ValueError):
            self.mem.add_record(kind="note", title="config",
                                body="api_key = abcdef123456")
        rec = self.mem.add_record(kind="note", title="config",
                                  body="api_key = abcdef123456", force=True)
        self.assertTrue(rec.id.startswith("note:"))

    # -- partition: active / superseded / rejected --------------------------
    def test_partition_and_rejected(self):
        old, dec = self.seed_redis_story()
        rej = self.mem.add_record(
            kind="rejected", client="claude",
            title="Rejected: native mobile app for v1",
            body="Web-first; patients book from phones via browser.",
            revisit_when="repeat-booking rate justifies an app")
        active, superseded, rejected = self.mem.partition(self.mem.load())
        self.assertEqual([r.id for r in active], [dec.id])
        self.assertEqual([r.id for r in superseded], [old.id])
        self.assertEqual([r.id for r in rejected], [rej.id])

    # -- search --------------------------------------------------------------
    def test_search_superseded_labelled_and_superseder_co_returned(self):
        old, dec = self.seed_redis_story()
        out = self.mem.search("session cache")
        ids = [x["record"].id for x in out["results"]]
        # The stale suggestion may surface, but never alone and never
        # unlabelled: the decision is co-returned and ranks first.
        self.assertIn(old.id, ids)
        self.assertIn(dec.id, ids)
        self.assertEqual(ids[0], dec.id)
        old_hit = next(x for x in out["results"] if x["record"].id == old.id)
        self.assertEqual(old_hit["superseded_by"], dec.id)

    def test_search_relaxed_cache_caching(self):
        self.mem.add_record(kind="note", title="Caching strategy",
                            body="We rely on caching at the edge.")
        out = self.mem.search("cache")
        self.assertEqual(out["mode"], "relaxed")
        self.assertEqual(len(out["results"]), 1)

    def test_search_arabic_folding(self):
        self.mem.add_record(
            kind="note", client="claude",
            title="حجز العيادة",
            body="المدرسة القريبة من العيادة هي نقطة التجمع، والحجز بالتليفون.")
        # Query with ه instead of ة and ا instead of أ-style spellings.
        out = self.mem.search("المدرسه")
        self.assertEqual(out["mode"], "strict")
        self.assertEqual(len(out["results"]), 1)
        out2 = self.mem.search("العياده الحجز")
        self.assertEqual(len(out2["results"]), 1)

    # -- brief ----------------------------------------------------------------
    def test_conflicting_successors_merge_orders_and_resolution(self):
        a, b = "dec:20260101-aaaaaa", "dec:20260101-bbbbbb"
        base = "## [note:20260101-000000] Initial choice\n- kind: note\n\nUse local storage.\n"
        left = (f"## [{a}] Storage choice\n- kind: decision\n"
                "- supersedes: note:20260101-000000\n- non-goals: remote services\n\nUse files.\n")
        right = (f"## [{b}] Storage choice\n- kind: decision\n"
                 "- supersedes: note:20260101-000000\n- non-goals: local files\n\nUse a service.\n")
        briefs = []
        for branches in ((left, right), (right, left)):
            with self.subTest(branches=branches):
                self.mem.path.write_text(base + "\n".join(branches), encoding="utf-8")
                brief = self.mem.brief()
                briefs.append(brief)
                for rid in (a, b):
                    self.assertIn(f"- [{rid}] CONFLICTING SUCCESSORS:", brief)
                self.assertIn("## Active decisions\n- (none yet)", brief)
                self.assertNotIn("## Non-goals", brief)
                self.assertIn(f"superseded by [{a}], [{b}]", brief)
                hits = self.mem.search("storage")["results"]
                initial = next(x for x in hits if x["record"].id == "note:20260101-000000")
                self.assertEqual(initial["superseded_by"], f"{a}, {b}")
                self.assertTrue({a, b}.issubset({x["record"].id for x in hits}))
                resolved = self.mem.add_record(
                    kind="decision", title="Use files after review",
                    supersedes=f"{a}, {b}")
                self.assertEqual(self.mem.load()[-1].supersedes,
                                 f"{a}, {b}")
                for word, rid in (("files", a), ("service", b)):
                    hits = self.mem.search(word)["results"]
                    stale = next(x for x in hits if x["record"].id == rid)
                    self.assertEqual(stale["superseded_by"], resolved.id)
                    self.assertIn(resolved.id, {x["record"].id for x in hits})
                clean = self.mem.brief()
                self.assertNotIn("CONFLICTING SUCCESSORS", clean)
                self.assertIn(f"- [{resolved.id}] Use files after review", clean)
                for rid in (a, b):
                    self.assertIn(f"- [{rid}] Storage choice -> superseded by [{resolved.id}]", clean)
        self.assertEqual(*briefs)

    def test_descendant_conflicts_remain_until_all_leaves_resolved(self):
        def record(rid, title, targets=""):
            return (f"## [{rid}] {title}\n- kind: decision\n"
                    f"- supersedes: {targets}\n- non-goals: {title}\n\n{title}\n")

        old, a, b, a2, partial, full = [f"dec:20260101-{n:06d}" for n in range(6)]
        other, x, y = [f"dec:20260102-{n:06d}" for n in range(3)]
        base = record(old, "Original")
        branches = [record(a, "Files", old), record(b, "Service", old),
                    record(a2, "Revised files", a)]
        independent = (record(other, "Other") + record(x, "Left", other)
                       + record(y, "Right", other))
        briefs = []
        for ordered in (branches, list(reversed(branches))):
            with self.subTest(order=ordered):
                self.mem.path.write_text(base + "".join(ordered) + independent,
                                         encoding="utf-8")
                brief = self.mem.brief()
                briefs.append(brief)
                for rid in (b, a2, x, y):
                    self.assertIn(f"- [{rid}] CONFLICTING SUCCESSORS:", brief)
                self.assertIn("## Active decisions\n- (none yet)", brief)
                self.assertNotIn("## Non-goals", brief)
                with self.mem.path.open("a", encoding="utf-8") as stream:
                    stream.write(record(partial, "Partial review", a2))
                brief = self.mem.brief()
                for rid in (b, partial, x, y):
                    self.assertIn(f"- [{rid}] CONFLICTING SUCCESSORS:", brief)
                with self.mem.path.open("a", encoding="utf-8") as stream:
                    stream.write(record(full, "Full review", f"{b}, {partial}"))
                brief = self.mem.brief()
                self.assertIn(f"- [{full}] Full review\n", brief)
                self.assertNotIn(f"- [{full}] CONFLICTING SUCCESSORS:", brief)
                for rid in (x, y):
                    self.assertIn(f"- [{rid}] CONFLICTING SUCCESSORS:", brief)
        self.assertEqual(*briefs)

    def test_normal_chain_has_no_conflicts(self):
        previous = self.mem.add_record(kind="decision", title="First")
        for title in ("Second", "Third"):
            previous = self.mem.add_record(kind="decision", title=title,
                                           supersedes=previous.id)
        self.assertNotIn("CONFLICTING SUCCESSORS", self.mem.brief())

    def test_duplicate_successors_are_not_conflicts(self):
        old = self.mem.add_record(kind="note", title="Initial choice")
        for client in ("alpha", "beta"):
            self.mem.add_record(kind="decision", title="Use files", body="Same outcome.",
                                client=client, supersedes=old.id)
        self.assertNotIn("CONFLICTING SUCCESSORS", self.mem.brief())

    def test_multi_target_validates_every_id(self):
        old = self.mem.add_record(kind="note", title="Initial choice")
        before = self.mem.path.read_bytes()
        for targets in (f"{old.id}, missing", f"missing, {old.id}", f"{old.id},"):
            with self.subTest(targets=targets), self.assertRaises(ValueError):
                self.mem.add_record(kind="decision", title="Resolve", supersedes=targets)
        self.assertEqual(self.mem.path.read_bytes(), before)

    def test_brief_sections(self):
        old, dec = self.seed_redis_story()
        self.mem.add_record(kind="rejected", title="Rejected: SMS reminders",
                            body="WhatsApp reminders are cheaper and read more.",
                            revisit_when="WhatsApp delivery rate drops")
        self.mem.add_record(kind="handoff", client="claude",
                            title="Handoff: booking form half done",
                            body="Done: form UI. Next: wire Paymob webhook.")
        brief = self.mem.brief()
        self.assertIn("## Active decisions", brief)
        self.assertIn(dec.id, brief)
        self.assertIn("revisit when: session volume", brief)
        self.assertIn("## Rejected (do not revive)", brief)
        self.assertIn("SMS reminders", brief)
        self.assertIn("## Non-goals", brief)
        self.assertIn("no new infrastructure services", brief)
        self.assertIn("## Latest handoff", brief)
        self.assertIn("wire Paymob webhook", brief)
        self.assertIn("## Superseded (history — do not follow)", brief)
        self.assertIn(f"[{old.id}]", brief)
        self.assertIn(f"superseded by [{dec.id}]", brief)

    # -- metadata, tripwire, and symlink hardening ----------------------------
    def test_secret_tripwire_checks_metadata_fields(self):
        before = self.mem.path.read_bytes()
        for kwargs in (
            dict(kind="decision", title="Cache", rejected="sk-synthetic1234567890abcd", revisit_when="later"),
            dict(kind="rejected", title="Drop", revisit_when="token=synthetic_secret_value"),
            dict(kind="note", title="Scope", non_goals="store -----BEGIN PRIVATE KEY-----"),
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                self.mem.add_record(**kwargs)
            self.assertEqual(self.mem.path.read_bytes(), before)

    def test_metadata_newlines_and_forged_headers_rejected(self):
        before = self.mem.path.read_bytes()
        for kwargs in (
            dict(kind="decision", title="Cache", rejected="Redis\n- kind: note", revisit_when="later"),
            dict(kind="note", title="Body header", body="text\n## [dec:20261221-abcdef] Spoofed"),
            dict(kind="note", title="Bad option", options=["A\nB"]),
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                self.mem.add_record(**kwargs)
            self.assertEqual(self.mem.path.read_bytes(), before)

    def test_symlink_memory_file_refused(self):
        outside = Path(self.tmp.name) / "outside.md"
        outside.write_text("UNTOUCHED\n", encoding="utf-8")
        self.mem.path.unlink()
        self.mem.path.symlink_to(outside)
        with self.assertRaises(ValueError):
            self.mem.add_record(kind="note", title="Nope", body="Should fail")
        self.assertEqual(outside.read_text(encoding="utf-8"), "UNTOUCHED\n")


if __name__ == "__main__":
    unittest.main()
