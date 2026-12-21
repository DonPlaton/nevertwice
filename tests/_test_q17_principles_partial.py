"""An incomplete principle publication must not be reported as complete."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import _env_guard  # noqa: F401,E402 - isolate before engine import
import _test_q13_sqlite_concurrency as fixtures  # noqa: E402
from _test_q13_sqlite_concurrency import m  # noqa: E402
from nevertwice import consolidate_memory, principles  # noqa: E402


class PrinciplesPartialFailure(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.SQLiteCacheConcurrency()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)

    def test_promote_reports_failed_search_publication_and_preserves_note(self):
        principle = "Tarnish a resource-wrought chisel before scaling a workload."
        for project in ("project_a", "project_b"):
            m.write_typed_note(m.TYPE_FOLDER["pattern"],
                               {"title": "tarnish workload", "description": "workload",
                                "principle": principle, "entities": []},
                               project, "2026-09-23", [], "pattern")
        with (patch.object(m, "embed_text", return_value=[1.0, 0.0, 0.0]),
              patch.object(m, "update_embeddings", return_value=False) as publish):
            with self.assertRaises(RuntimeError):
                principles.promote(apply=True)
        publish.assert_called_once()
        notes = [p for p in (m.VAULT / "Patterns").glob("*.md")
                 if (m.parse_typed_stem(p.stem) or {}).get("project") == m.UNIVERSAL_PROJECT]
        self.assertEqual(len(notes), 1, "Already written universal note must be preserved")
        self.assertEqual(fixtures.NETWORK_ATTEMPTS, [])

    def test_retire_reports_failed_cache_publication_and_preserves_archive(self):
        stem = m.write_typed_note(m.TYPE_FOLDER["pattern"],
                                  {"title": "old principle", "description": "old"},
                                  m.UNIVERSAL_PROJECT, "2026-09-23", [], "pattern")
        source = m.VAULT / "Patterns" / (stem + ".md")
        self.assertTrue(source.is_file())
        with (patch.object(m, "load_embed_cache", return_value={stem: {"text": "old"}}),
              patch.object(m, "save_embed_cache", return_value=False) as publish):
            with self.assertRaises(RuntimeError):
                principles._retire_dropped(set(), apply=True)
        publish.assert_called_once()
        self.assertFalse(source.exists())
        self.assertTrue(list((source.parent / "Archive" / "Superseded").glob(stem + "*.md")))
        self.assertEqual(fixtures.NETWORK_ATTEMPTS, [])

    def test_consolidation_stops_on_principle_publication_failure(self):
        self.assertTrue(m.acquire_lock(timeout_s=3))
        try:
            with (patch.object(m, "embedder_available", return_value=False),
                  patch.object(principles, "PRINCIPLE_PROMOTE_ENABLED", True),
                  patch.object(principles, "promote", side_effect=m.CacheWriteUnavailable("incomplete search")) as promote,
                  patch.object(m, "_iter_contested_both",
                               side_effect=[([], []), AssertionError("continued after incomplete write")]) as later):
                with self.assertRaises(m.CacheWriteUnavailable):
                    consolidate_memory._run_consolidation(True, "APPLY", False)
                promote.assert_called_once_with(apply=True)
                self.assertEqual(later.call_count, 1)
        finally:
            m.release_lock()
        self.assertEqual(fixtures.NETWORK_ATTEMPTS, [])


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(PrinciplesPartialFailure)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if result.wasSuccessful() and result.testsRun == 3 and not result.skipped else 1)
