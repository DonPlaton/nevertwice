"""A stale FTS payload cannot override the current cache's source attribution."""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(HERE), str(ROOT)]
import _env_guard  # noqa: F401,E402
from _sandbox import make_sandbox  # noqa: E402
from nevertwice import api, episodic_store, index_sqlite, memory_hook as m  # noqa: E402

PROJECT = "current_evidence"
STEM = "episode-2026-10-10-stale-0"
USER = ("[Date: 2026-10-10 | Speaker: user] I have not selected a mistrelay681 route; "
        "the choice remains undecided.")
ASSISTANT = ("[Date: 2026-10-10] [Assistant context — hypothetical/suggestion ONLY, "
             "NOT a confirmed user fact] An unconfirmed mistrelay681 possibility "
             "is the thistledock492 route.")


class AssistantEvidenceStaleIndex(unittest.TestCase):
    def setUp(self):
        self.vault = make_sandbox(m, offline=True)

    def stale_index(self, current, old, current_confidence, old_confidence):
        record = (STEM, "pattern", PROJECT, "Current route evidence", current, "", current_confidence)
        episodic_store.persist(self.vault, "stale-index-session", PROJECT, [record], {})
        entry = episodic_store.load(self.vault)[STEM]
        m.save_embed_cache({STEM: {**entry, "desc": old, "confidence": old_confidence}})
        index_sqlite.build()
        # Publish the new authoritative generation without syncing the derived
        # accelerator, as can happen after an interrupted update or repair.
        m.save_embed_cache({STEM: entry})
        raw, mode = index_sqlite.search("mistrelay681", PROJECT, k=5)
        self.assertEqual(mode, "lexical(fts)")
        self.assertEqual([r["description"] for r in raw], [old], "fixture is not actually stale")

    def recall(self, query):
        with patch.dict(os.environ, {"NEVERTWICE_TELEMETRY_READONLY": "1"}):
            return api.recall(query, PROJECT, k=5, rerank=False, xrerank=False)

    def test_old_hypothetical_index_text_cannot_replace_current_confirmed_evidence(self):
        self.stale_index(USER, ASSISTANT, 0.9, 0.55)
        hits = self.recall("What route is recorded for mistrelay681?")
        self.assertEqual([r["description"] for r in hits], [USER])
        self.assertFalse(any("thistledock492" in r["description"] for r in hits))

    def test_old_confirmed_index_text_cannot_certify_current_assistant_only_evidence(self):
        self.stale_index(ASSISTANT, USER, 0.55, 0.9)
        before = {p.name: p.read_bytes() for p in (self.vault / "Episodes").glob("*.md")}
        hits = self.recall("What did you mention about mistrelay681?")
        self.assertEqual([r["description"] for r in hits], [ASSISTANT])
        self.assertTrue(all(r["low_confidence"] for r in hits))
        self.assertLess(m.load_embed_cache()[STEM]["confidence"], 0.9)
        self.assertEqual(before, {p.name: p.read_bytes()
                                  for p in (self.vault / "Episodes").glob("*.md")})


if __name__ == "__main__":
    result = unittest.main(verbosity=2, exit=False).result
    raise SystemExit(0 if result.testsRun > 0 and result.wasSuccessful() else 1)
