"""Acceptance for the SQLite rebuild publication order, on a disposable package."""
from contextlib import contextmanager, redirect_stderr
import io
from pathlib import Path
from queue import Queue
import subprocess
import sys
from threading import Thread
import unittest
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
PACKAGE_ROOT = HERE.parent
sys.path[:0] = [str(HERE), str(PACKAGE_ROOT)]
import _env_guard  # noqa: F401,E402 - isolate before engine import
import _test_q13_sqlite_concurrency as fixture_module  # noqa: E402
from _test_q13_sqlite_concurrency import MARKERS, bind_vault, index, indexed_descriptions, m  # noqa: E402


def observe_admission(original, callback):
    """Run the writer after coherent admission, in either reader interface."""
    def load(*args, **kwargs):
        admitted = original(*args, **kwargs)
        records = admitted[0] if isinstance(admitted, tuple) else admitted
        callback(records)
        return admitted

    return load


class BuildPublication(unittest.TestCase):
    def setUp(self):
        self.fixture = fixture_module.SQLiteCacheConcurrency()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)

    @contextmanager
    def writer_holds_lock(self):
        cmd = [sys.executable, "-B", "-X", "utf8", str(HERE / Path(__file__).name),
               "--hold-writer", str(self.fixture.vault)]
        with subprocess.Popen(cmd, cwd=PACKAGE_ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True, encoding="utf-8") as child:
            stdout = Queue()
            reader = Thread(target=lambda: stdout.put(child.stdout.readline()), daemon=True)
            reader.start()
            try:
                self.assertEqual(stdout.get(timeout=15).strip(), "writer holds lock")
                self.assertEqual(m._lock_file().read_text(encoding="ascii").strip(), str(child.pid))
                yield child.pid
            finally:
                if child.poll() is None:
                    child.stdin.write("release\n")
                    child.stdin.flush()
                remaining, stderr = child.communicate(timeout=15)
                reader.join(timeout=5)
                self.assertEqual((child.returncode, remaining, stderr), (0, "", ""))

    def rebuild(self):
        try:
            return index.build(), None
        except RuntimeError as exc:
            return None, exc

    def assert_retry(self, error):
        self.assertIsNotNone(error, "Unsafe rebuild reported success")
        self.assertIs(type(error), getattr(m, "CacheReadUnavailable", None))
        self.assertIn("retry", str(error).lower())

    def test_acknowledged_append_after_cache_admission_survives_rebuild(self):
        admitted, receipts = [], []

        def append_after_read(data):
            if not receipts:
                admitted.append(set(data))
                receipts.append(self.fixture.append(MARKERS[2]))

        initial = set(self.fixture.rows)
        m._forget_memo()
        with patch.object(m, "load_embed_cache", observe_admission(m.load_embed_cache, append_after_read)):
            count, error = self.rebuild()
        self.assertEqual(admitted, [initial])
        self.fixture.assert_storage(receipts[0])
        self.assertEqual(indexed_descriptions(), self.fixture.rows,
                         "Rebuild removed a record the writer confirmed in SQLite")
        if error is None:
            self.assertEqual(count, len(self.fixture.rows))
        else:
            self.assert_retry(error)
        self.fixture.assert_ready_prompt(MARKERS[2])

    def test_busy_does_not_open_sqlite_for_publication_or_wait_for_retry(self):
        before = indexed_descriptions()
        primary, journal = (m.EMBED_CACHE.read_bytes(), m._journal_path().read_bytes())
        with self.writer_holds_lock() as pid:
            with (
                patch.object(index, "_connect", wraps=index._connect) as connect,
                patch.object(m.time, "sleep", side_effect=AssertionError("Busy build waited for another attempt")),
            ):
                count, error = self.rebuild()
            self.assertEqual(m._lock_file().read_text(encoding="ascii").strip(), str(pid))
            self.assertEqual((m.EMBED_CACHE.read_bytes(), m._journal_path().read_bytes()),
                             (primary, journal))
            self.assertEqual(indexed_descriptions(), before)
            self.assertIsNone(count)
            self.assert_retry(error)
            connect.assert_not_called()
        self.assertFalse(m._lock_file().exists())
        self.assertEqual(index.build(), len(before))

    def test_caller_keeps_its_lock_on_success_and_failure(self):
        self.assertTrue(m.acquire_lock(timeout_s=3))
        try:
            with (
                patch.object(m, "acquire_lock", side_effect=AssertionError("Tried to reacquire own lock")),
                patch.object(m, "release_lock", side_effect=AssertionError("Released caller's lock")),
            ):
                self.assertEqual(index.build(), len(self.fixture.rows))
                self.assertTrue(m.holds_lock())
                with patch.object(m, "_iter_all_notes", side_effect=OSError("synthetic read failure")):
                    with self.assertRaisesRegex(OSError, "synthetic read failure"):
                        index.build()
                self.assertTrue(m.holds_lock())
        finally:
            m.release_lock()
        self.assertEqual(indexed_descriptions(), self.fixture.rows)

    def test_rebuild_releases_owned_lock_and_rolls_back_sql_failure(self):
        leases = []

        def fail_inside_transaction():
            leases.append(m.holds_lock())
            raise OSError("synthetic read failure")

        with patch.object(m, "_iter_all_notes", fail_inside_transaction):
            with self.assertRaisesRegex(OSError, "synthetic read failure"):
                index.build()
        self.assertFalse(m._lock_file().exists())
        self.assertEqual(indexed_descriptions(), self.fixture.rows)
        self.assertEqual(leases, [True], "SQLite publication requires the current vault lease")
        self.assertEqual(index.build(), len(self.fixture.rows))

    def test_churn_after_admission_fails_explicitly_and_preserves_confirmed_rows(self):
        receipts = []

        def append_after_every_read(data):
            self.assertLess(len(receipts), 3, "Publication exceeded the allowed attempts")
            self.assertEqual({stem: row["desc"] for stem, row in data.items()}, self.fixture.rows)
            receipts.append(self.fixture.append(MARKERS[2 + len(receipts)]))

        m._forget_memo()
        with patch.object(m, "load_embed_cache", observe_admission(m.load_embed_cache, append_after_every_read)):
            count, error = self.rebuild()
        self.assertTrue(receipts)
        self.fixture.assert_storage(receipts[-1])
        self.assertEqual(indexed_descriptions(), self.fixture.rows)
        self.assertEqual(len(receipts), 3)
        self.assertIsNone(count)
        self.assert_retry(error)
        self.assertEqual(index.build(), len(self.fixture.rows))
        self.fixture.assert_ready_prompt(MARKERS[-1])

    def test_ready_hook_keeps_its_sqlite_only_read_path(self):
        with (
            patch.object(m, "acquire_lock", side_effect=AssertionError("Ready hook attempted a lock")),
            patch.object(m, "_lock_gate_file", side_effect=AssertionError("Ready hook accessed the lock gate")),
        ):
            self.fixture.assert_ready_prompt(MARKERS[1])

    def test_direct_sqlite_build_cli_reports_busy_status(self):
        stderr = io.StringIO()
        with self.writer_holds_lock(), patch.object(sys, "argv", ["index_sqlite.py", "build"]), redirect_stderr(stderr):
            self.assertEqual(index.main(), 75)
        self.assertIn("retry", stderr.getvalue().lower())
        self.assertNotIn(str(self.fixture.vault), stderr.getvalue())
        self.assertEqual(indexed_descriptions(), self.fixture.rows)

    def test_q13_preserves_three_attempt_limit_and_accepts_a_recovered_generation(self):
        for case in (
            "test_rebuild_includes_writer_acknowledged_during_old_journal_read",
            "test_exhausted_rebuild_keeps_acknowledged_sqlite_rows_and_recovers",
        ):
            with self.subTest(case=case):
                fixture = fixture_module.SQLiteCacheConcurrency()
                fixture.setUp()
                try:
                    getattr(fixture, case)()
                finally:
                    fixture.tearDown()


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--hold-writer":
        bind_vault(Path(sys.argv[2]))
        assert m.acquire_lock(timeout_s=3)
        try:
            print("writer holds lock", flush=True)
            assert sys.stdin.readline().strip() == "release"
        finally:
            m.release_lock()
    else:
        unittest.main(verbosity=2)
