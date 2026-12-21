"""SQLite rebuild must release its vault lease when the file gate exit fails."""
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import _env_guard  # noqa: F401,E402 - isolate before engine import
import _test_q13_sqlite_concurrency as fixtures  # noqa: E402 - isolates before engine import
from _test_q13_sqlite_concurrency import index, indexed_descriptions, m  # noqa: E402


class GateExitFailure(unittest.TestCase):
    def test_build_does_not_orphan_an_acquired_vault_lease(self):
        fixture = fixtures.SQLiteCacheConcurrency()
        fixture.setUp()
        self.addCleanup(fixture.tearDown)
        initial = indexed_descriptions()
        stem = "2026-01-07-nevertwice-pattern-test-q14-gate"
        extra = {stem: {"ntype": "pattern", "project": fixtures.PROJECT,
                        "title": "Gate recovery", "desc": "The gate recovery is verified."}}
        self.assertTrue(m.acquire_lock(timeout_s=3))
        try:
            self.assertTrue(m.save_embed_cache({**m.load_embed_cache(), **extra}, put=extra))
        finally:
            m.release_lock()
        expected = {**initial, stem: extra[stem]["desc"]}
        cache_bytes = (m.EMBED_CACHE.read_bytes(), fixture.journal.read_bytes())
        self.assertEqual(indexed_descriptions(), initial)
        self.assertFalse(m._lock_file().exists())

        gate_type = m._store_state.FileGate
        actual_exit = gate_type.__exit__
        injected = []

        def fail_after_real_exit(gate, *args):
            result = actual_exit(gate, *args)
            if not injected:
                self.assertEqual(m._lock_file().read_text(encoding="ascii").strip(), str(os.getpid()),
                                 "The real gate exit must follow a successful vault lease acquisition")
                injected.append(True)
                raise OSError("Synthetic gate exit failure after real release")
            return result

        count, refused = None, False
        with patch.object(gate_type, "__exit__", fail_after_real_exit):
            try:
                count = index.build()
            except m.CacheReadUnavailable:
                refused = True
        self.assertEqual(injected, [True], "SQLite rebuild did not encounter the injected failure")
        self.assertFalse(m._lock_file().exists(), "SQLite rebuild left an acquired vault lease behind")
        self.assertFalse(m.holds_lock())
        self.assertEqual((m.EMBED_CACHE.read_bytes(), fixture.journal.read_bytes()), cache_bytes)
        self.assertEqual(indexed_descriptions(), initial if refused else expected)
        self.assertEqual(count, None if refused else len(expected))

        self.assertEqual(index.build(), len(expected), "Normal rebuild must work after the failure")
        self.assertEqual(indexed_descriptions(), expected)
        self.assertFalse(m._lock_file().exists())


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(GateExitFailure)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if result.wasSuccessful() and result.testsRun == 1 and not result.skipped else 1)
