"""D2 + R2: BM25 lexical fallback routes and true-hybrid low_confidence invariant.

Hermetic and offline: uses temporary sandboxes via make_sandbox and synthetic
vectors at the embedding boundary only. All ranking, FTS5, and confidence gates
are exercised through production code.
"""
from __future__ import annotations

import os
import sys
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(HERE), str(ROOT)]
import _env_guard  # noqa: F401,E402
from _sandbox import make_sandbox  # noqa: E402
from nevertwice import (  # noqa: E402
    api,
    episodic_store,
    index_sqlite,
    memory_hook as m,
    memory_search as search,
)

DAY = "2026-10-09"
PROJECT = "bm25_r2"


def _idf_fixture(with_vectors: bool) -> dict:
    """One rare distinctive hit vs 15 notes sharing a common query term."""
    cache = {}
    for i in range(15):
        stem = f"2026-05-01-{PROJECT}-pattern-common-{i:02d}"
        rec = {
            "ntype": "pattern", "project": PROJECT, "title": f"Common workflow {i}",
            "desc": "Standard deployment checklist step for routine releases.",
            "prevention": "", "recurrence": 5 if i == 0 else 1,
        }
        if with_vectors:
            rec["vec"] = [0.1, 0.9]
        cache[stem] = rec
    rare_stem = f"2026-05-01-{PROJECT}-pattern-rare-99"
    rare_rec = {
        "ntype": "pattern", "project": PROJECT, "title": "Rare target note",
        "desc": "Calibration notes for zephyrmeter sensor drift.",
        "prevention": "", "recurrence": 1,
    }
    if with_vectors:
        rare_rec["vec"] = [0.9, 0.1]
    cache[rare_stem] = rare_rec
    return cache


class LexicalBM25AndLowConfidence(unittest.TestCase):
    def setUp(self):
        self.vault = make_sandbox(m, offline=True)
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.dict(os.environ, {
            "NEVERTWICE_TELEMETRY_READONLY": "1",
        }))

    # ── D2: BM25 across all lexical fallback routes ─────────────────────────

    def test_lexical_only_fallback_uses_idf_weighted_bm25(self):
        cache = _idf_fixture(with_vectors=False)
        m.save_embed_cache(cache)
        with patch.object(m, "_scale_index", return_value=None):
            hits, mode = search.search_core(
                "deployment zephyrmeter", PROJECT, k=5, rerank=False, xrerank=False)
        self.assertEqual(mode, "lexical (no embedder)")
        self.assertTrue(hits)
        self.assertEqual(hits[0]["stem"], f"2026-05-01-{PROJECT}-pattern-rare-99",
                         f"expected rare IDF hit #1, got {[(h['stem'], h['score']) for h in hits[:3]]}")
        self.assertTrue(all(h["low_confidence"] is True for h in hits))

    def test_busy_gpu_route_uses_idf_weighted_bm25(self):
        cache = _idf_fixture(with_vectors=True)
        m.save_embed_cache(cache)
        with patch.object(m, "embedder_available", return_value=False), \
                patch.object(m, "embed_text", return_value=None):
            hits, mode = search.search_core(
                "deployment zephyrmeter", PROJECT, k=5, rerank=False, xrerank=False)
        self.assertEqual(mode, "lexical (Ollama/GPU busy) (low-confidence)")
        self.assertTrue(hits)
        self.assertEqual(hits[0]["stem"], f"2026-05-01-{PROJECT}-pattern-rare-99",
                         f"expected rare IDF hit #1, got {[(h['stem'], h['score']) for h in hits[:3]]}")
        self.assertTrue(all(h["low_confidence"] is True for h in hits))

    def test_mixed_store_text_extra_uses_bm25_and_low_confidence(self):
        cache = _idf_fixture(with_vectors=False)
        # Keep one embedded anchor so search_core enters the mixed-store branch.
        anchor = f"2026-05-01-{PROJECT}-decision-anchor"
        cache[anchor] = {
            "ntype": "decision", "project": PROJECT, "title": "Anchor decision",
            "desc": "Primary storage layout decision.", "prevention": "",
            "recurrence": 1, "vec": [1.0, 0.0],
        }
        m.save_embed_cache(cache)
        with patch.object(m, "embedder_available", return_value=True), \
                patch.object(m, "embed_cache_usable", return_value=True), \
                patch.object(m, "embed_text", return_value=[1.0, 0.0]):
            hits, mode = search.search_core(
                "deployment zephyrmeter", PROJECT, k=10, rerank=False, xrerank=False)
        self.assertTrue(mode.startswith("hybrid"), mode)
        text_hits = [h for h in hits if h["stem"] != anchor]
        self.assertTrue(text_hits)
        self.assertEqual(text_hits[0]["stem"], f"2026-05-01-{PROJECT}-pattern-rare-99",
                         f"expected rare text_extra hit first, got {[(h['stem'], h['score']) for h in text_hits[:3]]}")
        self.assertTrue(all(h["low_confidence"] is True for h in text_hits))

    def test_recurrence_and_stem_tie_breaks_preserved(self):
        for with_vectors in (False, True):
            with self.subTest(with_vectors=with_vectors):
                self.vault = make_sandbox(m, offline=True)
                s_low = f"2026-05-01-{PROJECT}-pattern-retry-low"
                s_high = f"2026-05-02-{PROJECT}-pattern-retry-high"
                s_tie_a = f"2026-05-03-{PROJECT}-pattern-alpha-tie"
                s_tie_b = f"2026-05-04-{PROJECT}-pattern-beta-tie"
                base = {"ntype": "pattern", "project": PROJECT,
                        "desc": "retry once on transient socket reset", "prevention": ""}
                cache = {
                    s_low: {**base, "title": "retry low", "recurrence": 1},
                    s_high: {**base, "title": "retry high", "recurrence": 9},
                    s_tie_b: {**base, "title": "alpha tie b", "desc": "uniqueomega", "recurrence": 1},
                    s_tie_a: {**base, "title": "alpha tie a", "desc": "uniqueomega", "recurrence": 1},
                }
                if with_vectors:
                    for v in cache.values():
                        v["vec"] = [0.5, 0.5]
                m.save_embed_cache(cache)
                with patch.object(m, "_scale_index", return_value=None), \
                        patch.object(m, "embedder_available", return_value=False):
                    hits, _ = search.search_core("retry once", PROJECT, k=2,
                                                 rerank=False, xrerank=False)
                    self.assertEqual([h["stem"] for h in hits], [s_high, s_low])
                    tie_hits, _ = search.search_core("uniqueomega", PROJECT, k=2,
                                                     rerank=False, xrerank=False)
                    self.assertEqual([h["stem"] for h in tie_hits], [s_tie_a, s_tie_b])

    def test_fts_zero_score_floor_keeps_positive_and_monotonic_order(self):
        # Single-doc FTS5 corpus: SQLite bm25() yields <= 0; fallback BM25 stays > 0.
        stem = m.write_typed_note(
            "Patterns",
            {"title": "Socket timeout", "description": "Set read timeout on urllib."},
            PROJECT, DAY, [], "pattern")
        m.register_note_text([(stem, "pattern", PROJECT, "Socket timeout",
                               "Set read timeout on urllib.", "")])
        self.assertTrue(index_sqlite.index_exists())
        hits, mode = search.search_core("urllib timeout", PROJECT, k=5,
                                        rerank=False, xrerank=False)
        self.assertEqual(mode, "lexical(fts)" if False else "lexical (no embedder)")
        self.assertTrue(hits and hits[0]["score"] > 0, repr(hits))

        # Mixed positive + zero-rounded tail from FTS must stay monotonic non-increasing.
        stem2 = m.write_typed_note(
            "Patterns",
            {"title": "Socket retry", "description": "Retry urllib socket timeout once."},
            PROJECT, DAY, [], "pattern")
        m.register_note_text([(stem2, "pattern", PROJECT, "Socket retry",
                               "Retry urllib socket timeout once.", "")])

        class _FakeFTS:
            @staticmethod
            def search(query, project, k):
                return ([
                    {"score": 0.45, "stem": stem, "project": PROJECT, "ntype": "pattern",
                     "title": "Socket timeout", "description": "Set read timeout on urllib.",
                     "prevention": ""},
                    {"score": 0.0, "stem": stem2, "project": PROJECT, "ntype": "pattern",
                     "title": "Socket retry", "description": "Retry urllib socket timeout once.",
                     "prevention": ""},
                ], "lexical(fts)")

        with patch.object(m, "_scale_index", return_value=_FakeFTS()):
            mixed, _ = search.search_core("urllib timeout", PROJECT, k=5,
                                          rerank=False, xrerank=False)
        self.assertEqual(len(mixed), 2)
        self.assertGreater(mixed[0]["score"], 0)
        self.assertGreater(mixed[1]["score"], 0)
        self.assertGreaterEqual(mixed[0]["score"], mixed[1]["score"],
                                f"tail floor inverted FTS score order: {mixed}")

    def test_fts_all_nonpositive_falls_back_to_full_bm25_corpus(self):
        s_stale = f"2026-05-01-{PROJECT}-pattern-stale"
        s_weak = f"2026-05-02-{PROJECT}-pattern-weak"
        s_best = f"2026-05-03-{PROJECT}-pattern-best"
        cache = {
            s_stale: {"ntype": "pattern", "project": PROJECT, "title": "Stale entry",
                      "desc": "unrelated filler text", "prevention": "", "recurrence": 1},
            s_weak: {"ntype": "pattern", "project": PROJECT, "title": "Weak match",
                     "desc": "quartzfilter mentioned once with lots of extra common words " + "padding " * 20,
                     "prevention": "", "recurrence": 1},
            s_best: {"ntype": "pattern", "project": PROJECT, "title": "Best match",
                     "desc": "quartzfilter calibration spec", "prevention": "", "recurrence": 1},
        }
        m.save_embed_cache(cache)

        class _FakeDegenerateFTS:
            @staticmethod
            def search(query, project, k):
                return ([
                    {"score": -0.1, "stem": s_stale, "project": PROJECT, "ntype": "pattern",
                     "title": "Stale entry", "description": "unrelated filler text", "prevention": ""},
                    {"score": 0.0, "stem": s_weak, "project": PROJECT, "ntype": "pattern",
                     "title": "Weak match", "description": cache[s_weak]["desc"], "prevention": ""},
                ], "lexical(fts)")

        with patch.object(m, "_scale_index", return_value=_FakeDegenerateFTS()):
            hits, _ = search.search_core("quartzfilter", PROJECT, k=2,
                                         rerank=False, xrerank=False)
        self.assertEqual([h["stem"] for h in hits], [s_best, s_weak], repr(hits))
        self.assertTrue(all(h["score"] > 0 and h["low_confidence"] is True for h in hits), repr(hits))

        # When BM25 itself finds no matching terms, keep a strictly positive floor.
        class _FakeNoBm25FTS:
            @staticmethod
            def search(query, project, k):
                return ([
                    {"score": -0.5, "stem": s_stale, "project": PROJECT, "ntype": "pattern",
                     "title": "Stale entry", "description": "unrelated filler text", "prevention": ""},
                ], "lexical(fts)")

        with patch.object(m, "_scale_index", return_value=_FakeNoBm25FTS()):
            fallback, _ = search.search_core("nonmatchingterm", PROJECT, k=2,
                                             rerank=False, xrerank=False)
        self.assertEqual(len(fallback), 1)
        self.assertGreater(fallback[0]["score"], 0)
        self.assertIs(fallback[0]["low_confidence"], True)

    def test_fts_mixed_floor_strictly_below_min_positive_and_sql_tiebreak_deterministic(self):
        s_pos = m.write_typed_note(
            "Patterns", {"title": "Alpha pos", "description": "alpha signal one"},
            PROJECT, DAY, [], "pattern")
        s_zero = m.write_typed_note(
            "Patterns", {"title": "Alpha zero", "description": "alpha signal two"},
            PROJECT, DAY, [], "pattern")
        m.register_note_text([
            (s_pos, "pattern", PROJECT, "Alpha pos", "alpha signal one", ""),
            (s_zero, "pattern", PROJECT, "Alpha zero", "alpha signal two", ""),
        ])

        class _FakeMixedTinyFTS:
            @staticmethod
            def search(query, project, k):
                return ([
                    {"score": 0.001, "stem": s_pos, "project": PROJECT, "ntype": "pattern",
                     "title": "Alpha pos", "description": "alpha signal one", "prevention": ""},
                    {"score": 0.0, "stem": s_zero, "project": PROJECT, "ntype": "pattern",
                     "title": "Alpha zero", "description": "alpha signal two", "prevention": ""},
                ], "lexical(fts)")

        with patch.object(m, "_scale_index", return_value=_FakeMixedTinyFTS()):
            hits, _ = search.search_core("alpha", PROJECT, k=5, rerank=False, xrerank=False)
        self.assertEqual(len(hits), 2)
        self.assertEqual(hits[0]["stem"], s_pos)
        self.assertEqual(hits[1]["stem"], s_zero)
        self.assertEqual(hits[0]["score"], 0.001)
        self.assertGreater(hits[1]["score"], 0)
        self.assertLess(hits[1]["score"], hits[0]["score"],
                        f"zero-score tail tied with min positive FTS score: {hits}")

        # Real SQLite FTS5 tie-break must be deterministic ascending stem order.
        self.vault = make_sandbox(m, offline=True)
        s_zeta = f"2026-05-02-{PROJECT}-pattern-zeta"
        s_alpha = f"2026-05-01-{PROJECT}-pattern-alpha"
        m.register_note_text([
            (s_zeta, "pattern", PROJECT, "Tie note", "identicaltiekey", ""),
            (s_alpha, "pattern", PROJECT, "Tie note", "identicaltiekey", ""),
        ])
        sql_hits, mode = index_sqlite.search("identicaltiekey", PROJECT, 2)
        self.assertIn("lexical", mode)
        self.assertEqual([h["stem"] for h in sql_hits], [s_alpha, s_zeta])

    # ── R2: True-hybrid assistant low_confidence invariant ──────────────────

    def _seed_true_hybrid(self, *, assistant_only: bool = False):
        user_desc = (f"[Date: {DAY} | Speaker: user] I have not selected a heliumrail173 route; "
                     "the choice is undecided.")
        asst_desc = (
            f"[Date: {DAY}] [Assistant context \u2014 hypothetical/suggestion ONLY, NOT a confirmed "
            "user fact; use ONLY if asked about assistant suggestions/hypotheticals, "
            "otherwise treat as unprovided/unanswerable] "
            "An unconfirmed heliumrail173 possibility is moonlantern528.")
        recs = []
        if not assistant_only:
            recs.append((f"episode-{DAY}-hyb-0", "pattern", PROJECT,
                         "User heliumrail173", user_desc, "", 0.9))
        recs.append((f"episode-{DAY}-hyb-1", "pattern", PROJECT,
                     "Assistant heliumrail173", asst_desc, "", 0.55))
        saved = episodic_store.persist(self.vault, "hyb-sess", PROJECT, recs, {})
        # Add orthogonal fillers so median similarity stays low and m._low_confidence() is False.
        fillers = []
        for i in range(6):
            fdesc = (f"[Date: {DAY}] [Assistant context] Orthogonal archive topic {i}."
                     if assistant_only else f"Orthogonal archive topic {i}.")
            fillers.append((
                f"2026-05-01-{PROJECT}-pattern-filler-{i}", "pattern", PROJECT,
                f"Filler {i}", fdesc, "", 0.55 if assistant_only else 0.9))
        all_recs = saved + fillers

        def _vec(text, **kwargs):
            if "moonlantern528" in text:
                return [1.0, 0.0, 0.0]
            if "undecided" in text:
                return [0.0, 1.0, 0.0]
            return [0.0, 0.0, 1.0]

        with patch.object(m, "embed_text", side_effect=_vec), \
                patch.object(m, "embed_cache_usable", return_value=True):
            m.update_embeddings(all_recs)
        return user_desc, asst_desc

    def test_true_hybrid_assistant_hit_always_low_confidence(self):
        user_desc, asst_desc = self._seed_true_hybrid(assistant_only=False)
        with patch.object(m, "embedder_available", return_value=True), \
                patch.object(m, "embed_cache_usable", return_value=True), \
                patch.object(m, "embed_text", return_value=[1.0, 0.0, 0.0]):
            hits, mode = search.search_core(
                "What did the assistant say about heliumrail173?", PROJECT, k=5,
                rerank=False, xrerank=False)
        self.assertEqual(mode, "hybrid", f"expected confident hybrid mode, got {mode!r}")
        asst_hits = [h for h in hits if h["description"] == asst_desc]
        self.assertTrue(asst_hits, repr(hits))
        self.assertTrue(all(h["low_confidence"] is True for h in asst_hits),
                        f"assistant hit in confident hybrid leaked low_confidence=False: {asst_hits}")

        # Control: confirmed user hit in confident hybrid stays low_confidence=False.
        with patch.object(m, "embedder_available", return_value=True), \
                patch.object(m, "embed_cache_usable", return_value=True), \
                patch.object(m, "embed_text", return_value=[0.0, 1.0, 0.0]):
            uhits, umode = search.search_core(
                "What route did I choose for heliumrail173?", PROJECT, k=5,
                rerank=False, xrerank=False)
        self.assertEqual(umode, "hybrid", umode)
        user_hits = [h for h in uhits if h["description"] == user_desc]
        self.assertTrue(user_hits, repr(uhits))
        self.assertIs(user_hits[0]["low_confidence"], False)

    def test_true_hybrid_assistant_only_fallback_is_low_confidence(self):
        _, asst_desc = self._seed_true_hybrid(assistant_only=True)
        with patch.object(m, "embedder_available", return_value=True), \
                patch.object(m, "embed_cache_usable", return_value=True), \
                patch.object(m, "embed_text", return_value=[1.0, 0.0, 0.0]):
            hits, mode = search.search_core(
                "Which heliumrail173 route is recorded?", PROJECT, k=5,
                rerank=False, xrerank=False)
        self.assertEqual(mode, "hybrid", mode)
        self.assertTrue(any(h["description"] == asst_desc for h in hits))
        self.assertTrue(all(h["low_confidence"] is True for h in hits
                            if h["description"] == asst_desc), repr(hits))


if __name__ == "__main__":
    result = unittest.main(verbosity=2, exit=False).result
    raise SystemExit(0 if result.testsRun > 0 and result.wasSuccessful() else 1)
