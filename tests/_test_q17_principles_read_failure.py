"""Read failures after a principle note changes must report partial publication."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import _env_guard  # noqa: F401,E402 - isolate before engine import
import _test_q13_sqlite_concurrency as fixtures  # noqa: E402
from _test_q13_sqlite_concurrency import m  # noqa: E402
from nevertwice import principles  # noqa: E402


class PrincipleReadFailure(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.SQLiteCacheConcurrency()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)

    def test_failed_cache_read_after_promotion_is_partial_publication(self):
        principle = "Tarnish a resource-wrought chisel before scaling a workload."
        for project in ("project_a", "project_b"):
            m.write_typed_note(m.TYPE_FOLDER["pattern"],
                               {"title": "tarnish workload", "description": "workload",
                                "principle": principle, "entities": []},
                               project, "2026-09-23", [], "pattern")
        with (patch.object(m, "embed_text", return_value=[1.0, 0.0, 0.0]),
              patch.object(m, "update_embeddings", side_effect=m.CacheReadUnavailable("synthetic read failure")) as publish):
            with self.assertRaises(m.CacheWriteUnavailable):
                principles.promote(apply=True)
        publish.assert_called_once()
        notes = [p for p in (m.VAULT / "Patterns").glob("*.md")
                 if (m.parse_typed_stem(p.stem) or {}).get("project") == m.UNIVERSAL_PROJECT]
        self.assertEqual(len(notes), 1)
        self.assertEqual(fixtures.NETWORK_ATTEMPTS, [])

    def test_failed_cache_read_after_retirement_is_partial_publication(self):
        stem = m.write_typed_note(m.TYPE_FOLDER["pattern"],
                                  {"title": "old principle", "description": "old"},
                                  m.UNIVERSAL_PROJECT, "2026-09-23", [], "pattern")
        source = m.VAULT / "Patterns" / (stem + ".md")
        self.assertTrue(source.is_file())
        with patch.object(m, "load_embed_cache", side_effect=m.CacheReadUnavailable("synthetic read failure")) as load:
            with self.assertRaises(m.CacheWriteUnavailable):
                principles._retire_dropped(set(), apply=True)
        load.assert_called_once()
        self.assertFalse(source.exists())
        self.assertTrue(list((source.parent / "Archive" / "Superseded").glob(stem + "*.md")))
        self.assertEqual(fixtures.NETWORK_ATTEMPTS, [])


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(PrincipleReadFailure)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if result.wasSuccessful() and result.testsRun == 2 and not result.skipped else 1)
