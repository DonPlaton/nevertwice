"""A writer must release a granted vault lease after a gate cleanup error."""
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import _env_guard  # noqa: F401,E402 - isolate before engine import
from _sandbox import make_sandbox  # noqa: E402
from nevertwice import memory_hook as m  # noqa: E402


class VaultLockGateExitFailure(unittest.TestCase):
    def test_writer_does_not_orphan_a_granted_lease(self):
        vault = make_sandbox(m, offline=True)
        lock = vault / ".lock"
        self.assertFalse(lock.exists())
        self.assertNotIn(lock, m._LOCK_THREAD_OWNERS)
        gate_type = m._store_state.FileGate
        actual_exit = gate_type.__exit__
        injected = []

        def fail_after_real_exit(gate, *args):
            result = actual_exit(gate, *args)
            if not injected:
                self.assertEqual(lock.read_text(encoding="ascii").strip(), str(os.getpid()))
                self.assertIn(lock, m._LOCK_THREAD_OWNERS, "The writer must have been granted the lease")
                injected.append(True)
                raise OSError("Synthetic cleanup error after the real file gate exit")
            return result

        with patch.object(gate_type, "__exit__", fail_after_real_exit):
            acquired = m.acquire_lock(timeout_s=1)
        if acquired:
            try:
                self.assertTrue(m.holds_lock(), "Success must report a lease owned by the writer")
            finally:
                m.release_lock()
        self.assertEqual(injected, [True], "The writer must encounter the injected cleanup error")
        self.assertFalse(lock.exists(), "Writer acquisition orphaned a granted vault lease")
        self.assertNotIn(lock, m._LOCK_THREAD_OWNERS)
        self.assertFalse(m.holds_lock())

        self.assertTrue(m.acquire_lock(timeout_s=3), "The next writer must be able to acquire the lease")
        try:
            self.assertTrue(m.holds_lock())
        finally:
            m.release_lock()
        self.assertFalse(lock.exists())
        self.assertNotIn(lock, m._LOCK_THREAD_OWNERS)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(VaultLockGateExitFailure)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if result.wasSuccessful() and result.testsRun == 1 and not result.skipped else 1)
