"""A failed search update must stop contested-note consolidation."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import _env_guard  # noqa: F401,E402 - isolate before engine import
import _test_q13_sqlite_concurrency as fixtures  # noqa: E402
from _test_q13_sqlite_concurrency import m  # noqa: E402
from nevertwice import consolidate_memory  # noqa: E402


class ConsolidationMutationFailure(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.SQLiteCacheConcurrency()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        self.assertTrue(m.acquire_lock(timeout_s=3))
        self.addCleanup(m.release_lock)

    def pair(self, title, first, second):
        marker = m._FACTS_MARK
        old = m.write_typed_note(m.TYPE_FOLDER["decision"],
                                 {"title": title, "description": f"The setting is 30.{marker}the setting is 30"},
                                 "probe", first, ["t"], "decision", session_stem_="2026-06-01-1000-probe-session-aaaaaaaa")
        with patch.object(m, "EXPLICIT_RETIRE", "judge"):
            new = m.write_typed_note(
                m.TYPE_FOLDER["decision"],
                {"title": f"{title} revised", "description": f"The setting is 5.{marker}the setting is 5",
                 "supersedes": title},
                "probe", second, ["t"], "decision",
                session_stem_="2026-06-09-1100-probe-session-bbbbbbbb",
            )
        old_path = m.VAULT / "Decisions" / (old + ".md")
        self.assertIn(new, m._read_frontmatter_file(old_path).get("contested", []))
        return old, new

    def test_search_failure_after_retirement_stops_without_automatic_cache_rewrite(self):
        old1, _ = self.pair("queue depth alpha", "2026-05-01", "2026-05-02")
        old2, _ = self.pair("queue depth beta", "2026-06-01", "2026-06-09")
        judge_calls = []
        def judge(*args):
            judge_calls.append(args)
            return True
        with (patch.object(m, "sync_scale_index", side_effect=[True, False]) as sync,
              patch.object(m, "save_embed_cache", wraps=m.save_embed_cache) as save):
            with self.assertRaises(m.CacheWriteUnavailable):
                consolidate_memory.adjudicate_contested(apply=True, has_llm=True, judge=judge)
        self.assertEqual(len(judge_calls), 2)
        self.assertEqual(sync.call_count, 2)
        save.assert_not_called()
        for stem in (old1, old2):
            self.assertTrue(list((m.VAULT / "Decisions" / "Superseded").glob(stem + "*.md")))
        self.assertEqual(fixtures.NETWORK_ATTEMPTS, [])


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(ConsolidationMutationFailure)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if result.wasSuccessful() and result.testsRun == 1 and not result.skipped else 1)
