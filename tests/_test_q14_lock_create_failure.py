"""A failed PID verification must not orphan a vault lease during SQLite rebuild."""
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


class LockCreateFailure(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.SQLiteCacheConcurrency()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)

    def inject_pid_verification_failure(self):
        lock = m._lock_file()
        self.assertFalse(lock.exists())
        self.assertNotIn(lock, m._LOCK_THREAD_OWNERS)
        actual_read = Path.read_text
        injected = []

        def fail_first_pid_verification(path, *args, **kwargs):
            if path == lock and not injected and path not in m._LOCK_THREAD_OWNERS and path.is_file():
                self.assertEqual(actual_read(path, *args, **kwargs).strip(), str(os.getpid()),
                                 "A real PID must have been published before verification fails")
                injected.append(True)
                raise OSError("Synthetic PID verification failure after writing the lock")
            return actual_read(path, *args, **kwargs)

        return patch.object(Path, "read_text", fail_first_pid_verification), injected

    def assert_lease_released(self):
        lock = m._lock_file()
        self.assertFalse(lock.exists(), "PID verification failure orphaned a real vault lease")
        self.assertNotIn(lock, m._LOCK_THREAD_OWNERS)
        self.assertFalse(m.holds_lock())

    def test_build_recovers_from_pid_verification_error(self):
        initial = indexed_descriptions()
        stem = "2026-01-07-nevertwice-pattern-test-q14-pid-verification"
        description = "A new entry is durable before SQLite rebuild."
        extra = {stem: {"ntype": "pattern", "project": fixtures.PROJECT,
                        "title": "PID verification recovery", "desc": description}}
        self.assertTrue(m.acquire_lock(timeout_s=3))
        try:
            self.assertTrue(m.save_embed_cache({**m.load_embed_cache(), **extra}, put=extra))
        finally:
            m.release_lock()
        expected = {**initial, stem: description}
        cache_bytes = (m.EMBED_CACHE.read_bytes(), self.fixture.journal.read_bytes())
        self.assertEqual(indexed_descriptions(), initial)

        count, refused = None, False
        injection, injected = self.inject_pid_verification_failure()
        with injection:
            try:
                count = index.build()
            except m.CacheReadUnavailable:
                refused = True
        self.assertEqual(injected, [True], "SQLite rebuild did not encounter the injected failure")
        self.assert_lease_released()
        self.assertEqual((m.EMBED_CACHE.read_bytes(), self.fixture.journal.read_bytes()), cache_bytes)
        self.assertEqual(indexed_descriptions(), initial if refused else expected)
        self.assertEqual(count, None if refused else len(expected))

        self.assertEqual(index.build(), len(expected), "Normal rebuild must work after the failure")
        self.assertEqual(indexed_descriptions(), expected)
        self.assert_lease_released()

    def test_regular_writer_recovers_from_pid_verification_error(self):
        injection, injected = self.inject_pid_verification_failure()
        with injection:
            acquired = m.acquire_lock(timeout_s=1)
        if acquired:
            try:
                self.assertTrue(m.holds_lock())
            finally:
                m.release_lock()
        self.assertEqual(injected, [True], "The writer did not encounter the injected failure")
        self.assert_lease_released()

        self.assertTrue(m.acquire_lock(timeout_s=3), "A writer must be able to acquire the lock again")
        m.release_lock()
        self.assert_lease_released()


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(LockCreateFailure)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if result.wasSuccessful() and result.testsRun == 2 and not result.skipped else 1)
