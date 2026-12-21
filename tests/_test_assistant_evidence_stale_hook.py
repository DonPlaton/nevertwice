"""A hook supplied with a current cache must not rank stale index payloads."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(HERE), str(ROOT)]
import _env_guard  # noqa: F401,E402
import _test_assistant_evidence_stale_index as fixture  # noqa: E402
from nevertwice import episodic_store, index_sqlite, memory_hook as m  # noqa: E402


class AssistantEvidenceStaleHook(unittest.TestCase):
    def setUp(self):
        self.store = fixture.AssistantEvidenceStaleIndex()
        self.store.setUp()

    @staticmethod
    def hook(cache, query="What route have I selected for mistrelay681?"):
        return m.retrieve_relevant(fixture.PROJECT, query, k=10, cache=cache,
                                   expand_hops=0, graph_expand=0, recency_fallback=False)

    def test_current_assistant_attribution_overrides_a_stale_confirmed_hook_row(self):
        self.store.stale_index(fixture.ASSISTANT, fixture.USER, 0.55, 0.9)
        record = ("episode-2026-10-10-current-1", "pattern", fixture.PROJECT,
                  "Calibration observation", "[Date: 2026-10-10 | Speaker: user] "
                  "The drill calibration is complete.", "", 0.9)
        episodic_store.persist(self.store.vault, "another-current-session", fixture.PROJECT,
                               [record], m.load_embed_cache())
        current = episodic_store.load(self.store.vault)
        m.save_embed_cache(current)
        self.assertEqual(self.hook(current), [],
                         "stale hook attribution admitted a current unconfirmed guess")

    def test_current_project_scope_overrides_a_stale_hook_index_scope(self):
        self.store.stale_index(fixture.USER, fixture.USER, 0.9, 0.9)
        current = m.load_embed_cache()
        current[fixture.STEM]["project"] = "different_workshop"
        m.save_embed_cache(current)
        self.assertEqual(self.hook(current), [],
                         "a stale index project bypassed the supplied cache's current scope")

    def test_current_body_is_never_ranked_with_an_old_index_vector(self):
        self.store.stale_index(fixture.USER, fixture.USER, 0.9, 0.9)
        old = m.load_embed_cache()
        old[fixture.STEM]["vec"] = [1.0, 0.0]
        m.save_embed_cache(old)
        index_sqlite.build()
        current = m.load_embed_cache()
        current[fixture.STEM]["vec"] = [0.0, 1.0]
        m.save_embed_cache(current)
        with patch.object(m, "embed_cache_usable", return_value=True), \
                patch.object(m, "embedder_available", return_value=True), \
                patch.object(m, "embed_text", return_value=[1.0, 0.0]):
            self.assertEqual(self.hook(current, "unrelatedquery925"), [],
                             "the hook used an old vector with the current evidence body")


if __name__ == "__main__":
    result = unittest.main(verbosity=2, exit=False).result
    raise SystemExit(0 if result.testsRun > 0 and result.wasSuccessful() else 1)
