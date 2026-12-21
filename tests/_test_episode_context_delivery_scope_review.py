"""Explicit assistant speech does not require proving an assistant-only scope.

The shared policy already authorizes this query shape. Context completion must
not add a whole-project confirmation scan after bounded source lookup.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import _env_guard  # noqa: F401,E402
from _sandbox import make_sandbox  # noqa: E402
from nevertwice import episodic_store as store, memory_hook as m  # noqa: E402


class ContextScopeReview(unittest.TestCase):
    def test_explicit_speech_context_does_not_scan_full_scope_to_authorize_fallback(self):
        vault = make_sandbox(m, offline=True)
        prefix = "[Date: 2026-10-13] [Assistant context — NOT a confirmed user fact] "
        texts = (prefix + "An amberworkshop735 proposal was discussed.",
                 prefix + "The tentative marker was obsidian.",
                 prefix + "An amberworkshop735 archive contains background. " + "Background detail. " * 20)
        records = [(f"episode-2026-10-13-scope-{i}", "pattern", "scope_review", f"Speech source {i}", text, "", 0.55)
                   for i, text in enumerate(texts)]
        saved = store.persist(vault, "scope-review-session", "scope_review", records, {})
        m.register_note_text(saved)
        cache = m.load_embed_cache()
        with patch.object(m, "_scale_index", return_value=None), \
                patch.object(m, "_assistant_fallback_allowed", wraps=m._assistant_fallback_allowed) as scanned:
            hits = m.retrieve_relevant("scope_review", "What did you mention about amberworkshop735?", 2,
                                       cache=cache, expand_hops=0, graph_expand=0, recency_fallback=False)
        self.assertTrue(hits)
        self.assertEqual(scanned.call_count, 0,
                         "explicit speech was already eligible; completion added a full-scope scan")


if __name__ == "__main__":
    result = unittest.main(verbosity=2, exit=False).result
    raise SystemExit(0 if result.testsRun > 0 and result.wasSuccessful() else 1)
