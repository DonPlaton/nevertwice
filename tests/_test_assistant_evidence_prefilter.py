"""A prefetched assistant-only slice is not proof of an assistant-only project."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(HERE), str(ROOT)]
import _env_guard  # noqa: F401,E402
from _sandbox import make_sandbox  # noqa: E402
from nevertwice import episodic_store, index_sqlite, memory_hook as m  # noqa: E402

PROJECT = "prefilter_evidence"
QUERY = "Which route did I select for meadowspan473?"
ASSISTANT = ("[Date: 2026-10-11] [Assistant context — hypothetical/suggestion ONLY, "
             "NOT a confirmed user fact] An unconfirmed meadowspan473 possibility "
             "is the fernplatform592 route.")
USER = "[Date: 2026-10-11 | Speaker: user] The drill calibration is complete."


class AssistantEvidencePrefilter(unittest.TestCase):
    def setUp(self):
        self.vault = make_sandbox(m, offline=True)

    def seed(self, *, confirmed_project):
        records = [(f"episode-2026-10-11-prefilter-{i}", "pattern", PROJECT,
                    "Candidate route", ASSISTANT, "", 0.55) for i in range(3)]
        saved = episodic_store.persist(self.vault, "prefilter-session", PROJECT, records, {})
        if confirmed_project:
            record = ("episode-2026-10-11-confirmed-0", "pattern", confirmed_project,
                      "Calibration observation", USER, "", 0.9)
            saved.extend(episodic_store.persist(
                self.vault, "confirmed-session", confirmed_project, [record], {}))
        with patch.object(m, "embed_cache_usable", return_value=True):
            m.update_embeddings(saved)
        raw = index_sqlite.iter_candidates(PROJECT, query=QUERY, limit=2)
        self.assertEqual(len(raw), 2, "the real FTS fixture was not prefetched")
        self.assertTrue(all("[Assistant context" in r["desc"] for _, r in raw))

    def test_confirmed_evidence_outside_prefilter_still_closes_factual_assistant_fallback(self):
        self.seed(confirmed_project=PROJECT)
        for supplied_cache in (False, True):
            with self.subTest(supplied_cache=supplied_cache), \
                    patch.object(m, "RETRIEVAL_PREFILTER_LIMIT", 2):
                hits = m.retrieve_relevant(
                    PROJECT, QUERY, k=10,
                    cache=m.load_embed_cache() if supplied_cache else None,
                    expand_hops=0, graph_expand=0, recency_fallback=False)
                self.assertEqual(hits, [],
                                 "a prefetched slice hid existing confirmed project evidence")

    def test_foreign_confirmation_does_not_close_prefetched_assistant_only_fallback(self):
        self.seed(confirmed_project="different_workshop")
        with patch.object(m, "RETRIEVAL_PREFILTER_LIMIT", 2):
            hits = m.retrieve_relevant(PROJECT, QUERY, k=10, expand_hops=0,
                                       graph_expand=0, recency_fallback=False)
        self.assertTrue(hits)
        self.assertTrue(all(h["episode_project"] == PROJECT for h in hits))
        sources = episodic_store.load(self.vault)
        self.assertTrue(all(sources[h["stem"]]["desc"] == ASSISTANT for h in hits))


if __name__ == "__main__":
    result = unittest.main(verbosity=2, exit=False).result
    raise SystemExit(0 if result.testsRun > 0 and result.wasSuccessful() else 1)
