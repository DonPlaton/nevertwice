"""Forgetting a note must not report complete when its search update fails."""
from contextlib import redirect_stderr, redirect_stdout
import io
from pathlib import Path
import sqlite3
import sys
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import _env_guard  # noqa: F401,E402 - isolate before engine import
import _test_q13_sqlite_concurrency as fixtures  # noqa: E402
from _test_q13_sqlite_concurrency import index, m  # noqa: E402
from nevertwice import remember as remember_cli  # noqa: E402


class ForgetPartialFailure(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.SQLiteCacheConcurrency()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        self.stem = next(iter(self.fixture.rows))
        self.source = m.VAULT / "Patterns" / (self.stem + ".md")
        self.assertTrue(self.source.is_file())
        self.assertIs(m._scale_index(), index)

    def attempt(self, target, attribute, failure):
        out, err = io.StringIO(), io.StringIO()
        with (patch.object(target, attribute, side_effect=failure) as fault,
              patch.object(m, "git_autocommit"), redirect_stdout(out), redirect_stderr(err)):
            status = remember_cli.do_forget(self.stem)
        fault.assert_called_once()
        self.assertNotEqual(status, 0, "An incomplete search update is not a completed forget")
        self.assertNotIn("forgotten →", out.getvalue().lower())
        self.assertRegex(err.getvalue().lower(), r"search|index")
        self.assertFalse(self.source.exists())
        self.assertTrue(list((self.source.parent / "Superseded").glob(self.stem + "*.md")),
                        "The already retired canonical note must remain preserved")
        self.assertIn(self.stem, fixtures.indexed_descriptions(), "The previous SQLite row must not vanish silently")
        self.assertFalse(m._lock_file().exists())
        self.assertEqual(fixtures.NETWORK_ATTEMPTS, [])

    def test_forget_reports_failed_cache_publication(self):
        self.attempt(m, "_journal_append", OSError("Synthetic forget journal failure"))
        m._forget_memo()
        self.assertIn(self.stem, m.load_embed_cache())

    def test_forget_reports_failed_sqlite_delete(self):
        self.attempt(index, "delete", sqlite3.OperationalError("Synthetic forget SQLite failure"))
        m._forget_memo()
        self.assertNotIn(self.stem, m.load_embed_cache())


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(ForgetPartialFailure)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if result.wasSuccessful() and result.testsRun == 2 and not result.skipped else 1)
