"""Retirement excludes stale recall without erasing live or historical evidence."""
from __future__ import annotations

import copy
from pathlib import Path
import sys
import unittest

import _env_guard  # noqa: F401 - before the engine bakes its store paths

ROOT = Path(_env_guard.__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "nevertwice"))
import memory_hook as m  # noqa: E402
from _sandbox import make_sandbox  # noqa: E402


def _no_backend(*args, **kwargs):
    raise AssertionError("Retirement recall regression must not call an embedder")


class RetirementRecall(unittest.TestCase):
    def setUp(self):
        self.addCleanup(setattr, m, "RETRIEVAL_DECAY_HALFLIFE", m.RETRIEVAL_DECAY_HALFLIFE)
        self.addCleanup(setattr, m, "RETRIEVAL_DECAY_FLOOR", m.RETRIEVAL_DECAY_FLOOR)
        m.RETRIEVAL_DECAY_FLOOR = .5

    def _store(self):
        vault = make_sandbox(m, "retirement_recall_", offline=True)
        m.embed_text = _no_backend
        m.embedder_available = _no_backend
        return vault

    def _note(self, path, project, ntype, date, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"---\ntype: {ntype}\nproject: {project}\nvalid_from: {date}\n---\n"
                        f"# HTTP timeout {value}\n\nUse {value}.\n", encoding="utf-8")

    def _record(self, project, ntype, value):
        return dict(ntype=ntype, project=project, title="HTTP timeout " + value,
                    desc="Use " + value + ".", prevention="", recurrence=1)

    def _capture(self, records, project):
        self.assertTrue(m.save_embed_cache(records, put=records))
        captured = copy.deepcopy(m.load_embed_cache())
        self.assertEqual(captured, records)
        self.assertIsNone(m._scale_candidates(project, cross=False, query="http timeout seconds"))
        return captured

    def _retire(self, original, successor, stale, project, ntype):
        writer = copy.deepcopy(stale)
        base = m.VAULT / m.TYPE_FOLDER[ntype]
        self._note(base / (successor + ".md"), project, ntype, "2026-10-01", "60 seconds")
        self.assertTrue(m.supersede_note(original, successor, cache=writer))
        self.assertFalse(original.exists())
        self.assertNotIn(original.stem, writer)
        self.assertIn(original.stem, stale)
        writer[successor] = self._record(project, ntype, "60 seconds")
        self.assertTrue(m.save_embed_cache(writer, put={successor: writer[successor]}, delete=[original.stem]))
        self.assertNotIn(original.stem, m.load_embed_cache())
        return writer

    def _primary(self, project, cache, k=1):
        return m.retrieve_relevant(project, "http timeout seconds", k, cache=cache,
                                   expand_hops=0, recency_fallback=False)

    def _cross(self, mode, cache, k=5):
        return m.retrieve_cross_project("retirement-reader", "http timeout seconds", k,
                                        cache=cache, mode=mode)

    def _archived(self, ntype="decision", half_life=365, collision=False):
        vault = self._store()
        m.RETRIEVAL_DECAY_HALFLIFE = half_life
        project = "retirement"
        old = f"2020-01-10-{project}-{ntype}-http-timeout"
        new = f"2026-10-01-{project}-{ntype}-http-timeout-current"
        base = vault / m.TYPE_FOLDER[ntype]
        original = base / "Archive" / (old + ".md")
        self._note(original, project, ntype, "2020-01-10", "30 seconds")
        stale = self._capture({old: self._record(project, ntype, "30 seconds")}, project)
        self.assertEqual(m._salience_mult(old, stale[old]), .5 if half_life == 365 else 1.0)
        self.assertTrue(m._live_note_exists(old, ntype), "Age archival is not retraction")
        self.assertIn(old, [h["stem"] for h in self._primary(project, stale)])
        if collision:
            self._note(original.parent / "Superseded" / original.name, project, ntype,
                       "2019-01-01", "prior preserved history")
        writer = self._retire(original, new, stale, project, ntype)
        self.assertEqual(self._primary(project, writer)[0]["stem"], new)
        self.assertTrue((original.parent / "Superseded").is_dir())
        return base, old, new, stale

    def _siblings(self, mode, retired=None, unknown=False):
        vault = self._store()
        project = m.UNIVERSAL_PROJECT if mode == "universal" else "retirement"
        ntype = "decision"
        older = f"2019-01-10-{project}-{ntype}-http-timeout"
        newer = f"2020-01-10-{project}-{ntype}-http-timeout"
        successor = f"2026-10-01-{project}-{ntype}-http-timeout-current"
        base = vault / m.TYPE_FOLDER[ntype]
        self._note(base / (older + ".md"), project, ntype, "2019-01-10", "15 seconds")
        self._note(base / (newer + ".md"), project, ntype, "2020-01-10", "30 seconds")
        records = {older: self._record(project, ntype, "15 seconds"), newer: self._record(project, ntype, "30 seconds")}
        dead = newer if retired == "newer" else older if retired == "older" else None
        if unknown:
            records[dead]["ntype"] = "unexpected-type"
        stale = self._capture(records, project)
        if dead:
            self._retire(base / (dead + ".md"), successor, stale, project, ntype)
            self.assertTrue((base / "Superseded" / (dead + ".md")).is_file())
            self.assertFalse(m._live_note_exists(dead, ntype), "This root retirement is already recognized")
        return base, project, older, newer, stale

    def test_archived_retirement_excludes_stale_primary_all_types_and_decay(self):
        for half_life in (365, 0):
            for ntype in ("pattern", "mistake", "decision"):
                with self.subTest(half_life=half_life, ntype=ntype):
                    _, old, _, stale = self._archived(ntype, half_life)
                    self.assertNotIn(old, [h["stem"] for h in self._primary("retirement", stale)])

    def test_archived_retirement_excludes_stale_cross_all_types_and_decay(self):
        for half_life in (365, 0):
            for ntype in ("pattern", "mistake", "decision"):
                with self.subTest(half_life=half_life, ntype=ntype):
                    _, old, _, stale = self._archived(ntype, half_life)
                    self.assertNotIn(old, [h["stem"] for h in self._cross("all", stale, 1)])

    def test_nested_retirement_collision_preserves_history_and_excludes_stale(self):
        base, old, _, _ = self._archived(collision=True)
        retired = base / "Archive" / "Superseded"
        self.assertIn("prior preserved history", (retired / (old + ".md")).read_text(encoding="utf-8"))
        self.assertIn("status: superseded", (retired / (old + "-2.md")).read_text(encoding="utf-8"))
        self.assertEqual(m._unique_path(base / "Archive", old).name, old + "-3.md")
        self.assertFalse(m._live_note_exists(old, "decision"))

    def test_asof_keeps_historical_interval_and_boundary_successor(self):
        _, old, new, _ = self._archived()
        before = m.as_of("retirement", "2020-06-01")
        after = m.as_of("retirement", "2026-10-01")
        self.assertIn(old, [h["stem"] for h in before])
        self.assertNotIn(old, [h["stem"] for h in after])
        self.assertIn(new, [h["stem"] for h in after])

    def test_live_copy_precedence_and_conservative_fallbacks(self):
        base, old, _, _ = self._archived()
        self.assertTrue(m._live_note_exists(old, "unexpected-type"))
        self.assertTrue(m._live_note_exists("", "decision"))
        self.assertTrue(m._live_note_exists("absent-without-retirement", "decision"))
        self.assertTrue(m._live_note_exists("absent-type-folder", "mistake"))
        self._note(base / (old + ".md"), "retirement", "decision", "2026-10-02", "90 seconds live copy")
        self.assertTrue(m._live_note_exists(old, "decision"))
        (base / (old + ".md")).unlink()
        self._note(base / "Archive" / (old + ".md"), "retirement", "decision", "2020-01-10", "75 seconds archive copy")
        self.assertTrue(m._live_note_exists(old, "decision"))

    def test_cross_retired_candidates_are_excluded_before_sibling_folding(self):
        for mode in ("all", "universal"):
            for retired in ("newer", "older"):
                with self.subTest(mode=mode, retired=retired):
                    _, _, older, newer, stale = self._siblings(mode, retired)
                    dead, live = (newer, older) if retired == "newer" else (older, newer)
                    hits = self._cross(mode, stale)
                    self.assertIn(live, [h["stem"] for h in hits])
                    self.assertNotIn(dead, [h["stem"] for h in hits])
                    self.assertTrue(all(dead not in h.get("earlier", []) for h in hits))

    def test_cross_live_folding_project_and_k_are_preserved(self):
        for mode in ("all", "universal"):
            with self.subTest(mode=mode):
                base, project, older, newer, stale = self._siblings(mode)
                hits = self._cross(mode, stale)
                self.assertEqual(len(hits), 1)
                self.assertEqual(hits[0]["stem"], newer)
                self.assertEqual(hits[0].get("earlier"), [older])
                independent = f"2021-01-10-{project}-decision-http-timeout-independent"
                self._note(base / (independent + ".md"), project, "decision", "2021-01-10", "independent seconds")
                stale[independent] = self._record(project, "decision", "independent seconds")
                self.assertTrue(m.save_embed_cache(stale, put={independent: stale[independent]}))
                wide, small = self._cross(mode, stale, 5), self._cross(mode, stale, 1)
                self.assertEqual(len(wide), 2)
                self.assertEqual(len(small), 1)
                self.assertTrue(all(h["project"] == project for h in wide))

    def test_cross_unknown_type_fallback_is_preserved(self):
        for mode in ("all", "universal"):
            with self.subTest(mode=mode):
                _, _, _, newer, stale = self._siblings(mode, "newer", unknown=True)
                self.assertTrue(m._live_note_exists(newer, "unexpected-type"))
                hits = self._cross(mode, stale, 1)
                self.assertEqual(len(hits), 1)
                self.assertEqual((hits[0]["stem"], hits[0]["ntype"]), (newer, "unexpected-type"))


if __name__ == "__main__":
    result = unittest.main(verbosity=2, exit=False).result
    raise SystemExit(0 if result.testsRun == 8 and result.wasSuccessful() else 1)
