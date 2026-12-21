"""An assistant evidence warning must leave room for the evidence in hook snippets."""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import _env_guard  # noqa: F401,E402
from _sandbox import make_sandbox  # noqa: E402
from nevertwice import episodic_store, memory_hook as m  # noqa: E402


class AssistantSnippet(unittest.TestCase):
    def test_short_original_reply_fits_with_its_role_warning_and_existing_budget(self):
        vault = make_sandbox(m, offline=True)
        answer = "A possible marker is a violet wax seal with reference RIVET-624."
        extraction = {"project_relevant": True, "session_summary": "A marker suggestion",
                      "patterns": [], "mistakes": [], "decisions": [], "context_update": ""}
        with patch.dict(os.environ, {"NEVERTWICE_EXTRACT_MODE": "all"}), \
                patch.object(m, "generate_json", return_value=extraction) as calls:
            self.assertTrue(m.process_session(
                "short-assistant", str(HERE.parent), "", "ingest", {},
                transcript_text="user: I have not selected a marker.\nassistant: " + answer,
                project_override="packing", timestamp="2026-10-12"))
        self.assertEqual(calls.call_count, 1)
        sources = episodic_store.load(vault)
        stem, source = next((s, r) for s, r in sources.items() if "[Assistant context" in r["desc"])
        before = (vault / source["episode_source"]).read_bytes()
        hit = {"stem": stem, "ntype": source["ntype"], "title": source["title"],
               "episode_project": "packing"}
        _, snippet = m._injection_note(hit)
        self.assertLessEqual(len(snippet), 220)
        self.assertIn(answer, snippet, "the role warning crowded a short original answer out")
        self.assertIn("[Assistant context", snippet)
        self.assertIn("NOT a confirmed user fact", snippet)
        self.assertNotIn("Speaker: user", snippet)
        self.assertEqual(before, (vault / source["episode_source"]).read_bytes())


if __name__ == "__main__":
    result = unittest.main(verbosity=2, exit=False).result
    raise SystemExit(0 if result.testsRun > 0 and result.wasSuccessful() else 1)
