"""Q21: import and revert must use the same vault lock across provenance publication."""
from pathlib import Path
import sys
import threading
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import _env_guard  # noqa: F401,E402 - isolate before engine import
import _test_q13_sqlite_concurrency as fixtures  # noqa: E402
from _test_q13_sqlite_concurrency import api, m  # noqa: E402
from nevertwice import migrate  # noqa: E402


class ImportLock(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.SQLiteCacheConcurrency()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)

    def test_remember_reuses_and_does_not_release_callers_lock(self):
        self.assertTrue(m.acquire_lock(timeout_s=3))
        try:
            with (patch.object(m, "acquire_lock", side_effect=AssertionError("nested acquire")),
                  patch.object(m, "git_autocommit")):
                stem = api.remember("q21 nested lock note", project=fixtures.PROJECT,
                                    description="synthetic", embed=False)
            self.assertTrue(stem)
            self.assertTrue(m.holds_lock(), "A nested operation must not release its caller's lock")
            self.assertIn(stem, fixtures.indexed_descriptions())
        finally:
            m.release_lock()
        self.assertFalse(m._lock_file().exists())

    def test_import_holds_lock_through_stamp_and_ledger_publication(self):
        path = self.fixture.vault / "q21-export.json"
        path.write_text("[]", encoding="utf8")
        record = migrate.record("q21 import lock note", source="generic", description="synthetic")
        started, proceed = threading.Event(), threading.Event()
        states, outcome = [], []
        real_stamp = migrate._stamp
        def stamp(*args):
            states.append(m.holds_lock())
            started.set()
            if not proceed.wait(10):
                raise TimeoutError("Synthetic stamp gate was not released")
            return real_stamp(*args)
        def importer():
            try:
                outcome.append(migrate.apply("generic", path, fixtures.PROJECT))
            except BaseException as exc:
                outcome.append(exc)
        with (patch.dict(migrate.PARSERS, {"generic": lambda p: [record]}),
              patch.object(migrate, "_stamp", side_effect=stamp),
              patch.object(m, "embed_text", return_value=None),
              patch.object(m, "git_autocommit")):
            worker = threading.Thread(target=importer, daemon=True)
            worker.start()
            try:
                self.assertTrue(started.wait(10), "Import did not reach provenance stamping")
                acquired = m.try_acquire_lock()
                if acquired:
                    m.release_lock()
            finally:
                proceed.set()
                worker.join(timeout=15)
            self.assertFalse(worker.is_alive())
        self.assertEqual(states, [True], "Import must still own the lock while stamping")
        self.assertFalse(acquired, "A competing writer must not enter before the import ledger is written")
        self.assertEqual(len(outcome), 1)
        self.assertIsInstance(outcome[0], dict, repr(outcome[0]))
        self.assertTrue(outcome[0]["ok"], outcome[0])
        self.assertTrue(any(entry["id"] == outcome[0]["batch"] for entry in migrate._ledger_load()))
        self.assertFalse(m._lock_file().exists())
        self.assertEqual(fixtures.NETWORK_ATTEMPTS, [])


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(ImportLock)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if result.wasSuccessful() and result.testsRun == 2 and not result.skipped else 1)
