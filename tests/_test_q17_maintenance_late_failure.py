"""A failed maintenance cache save must stop before later processing."""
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


class MaintenanceLateFailure(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.SQLiteCacheConcurrency()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)

    def test_failed_cache_save_stops_before_next_maintenance_stage(self):
        before = (m.EMBED_CACHE.read_bytes(), m._journal_path().read_bytes())
        failure = None
        self.assertTrue(m.acquire_lock(timeout_s=3))
        try:
            with (patch.object(m, "embed_cache_usable", return_value=True),
                  patch.object(m, "embedder_available", return_value=True),
                  patch.object(m, "embed_text", return_value=[0.25, 0.5]) as embed,
                  patch.object(m, "save_embed_cache", return_value=False) as save,
                  patch.object(consolidate_memory, "adjudicate_contested",
                               side_effect=AssertionError("Maintenance continued after failed save")) as next_stage):
                try:
                    consolidate_memory._run_consolidation(True, "APPLY", False)
                except Exception as exc:
                    failure = exc
            self.assertTrue(embed.called, "The test must reach the embedding upgrade")
            save.assert_called_once()
            self.assertIsInstance(failure, RuntimeError, "The failed save must be reported")
            next_stage.assert_not_called()
            self.assertEqual((m.EMBED_CACHE.read_bytes(), m._journal_path().read_bytes()), before)
            m._forget_memo()
            self.assertTrue(all("vec" not in row for row in m.load_embed_cache().values()))
        finally:
            m.release_lock()
        self.assertFalse(m._lock_file().exists())
        self.assertEqual(fixtures.NETWORK_ATTEMPTS, [])


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(MaintenanceLateFailure)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if result.wasSuccessful() and result.testsRun == 1 and not result.skipped else 1)
