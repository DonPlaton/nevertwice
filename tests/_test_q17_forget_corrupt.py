"""Forgetting must not mutate a note against a known incomplete cache."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import _env_guard  # noqa: F401,E402 - isolate before engine import
import _test_q13_sqlite_concurrency as fixtures  # noqa: E402
from _test_q13_sqlite_concurrency import m  # noqa: E402
from nevertwice import remember as remember_cli  # noqa: E402


class ForgetCorruptCache(unittest.TestCase):
    def test_known_corruption_is_reported_before_retiring_the_note(self):
        fixture = fixtures.SQLiteCacheConcurrency()
        fixture.setUp()
        self.addCleanup(fixture.tearDown)
        stem = next(iter(fixture.rows))
        note = m.VAULT / "Patterns" / (stem + ".md")
        note_bytes = note.read_bytes()
        primary = m.EMBED_CACHE
        backup = primary.with_name(primary.name + ".bak")
        self.assertIsInstance(json.loads(backup.read_text(encoding="utf8")), dict)
        primary.write_bytes(b"intentionally malformed primary")
        m._journal_path().write_text(json.dumps({"journal": 1, "base": m._snapshot_base()}) + "\n",
                                     encoding="utf8")
        m._forget_memo()
        before = primary.read_bytes(), backup.read_bytes(), m._journal_path().read_bytes()
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err), patch.object(m, "git_autocommit"):
            status = remember_cli.do_forget(stem)
        self.assertNotEqual(status, 0, "An incomplete cache cannot authorize retiring a note")
        self.assertTrue(note.is_file(), "Known corruption must be detected before moving the note")
        self.assertEqual(note.read_bytes(), note_bytes)
        self.assertEqual((primary.read_bytes(), backup.read_bytes(), m._journal_path().read_bytes()), before)
        self.assertRegex(err.getvalue().lower(), r"search|cache|index")
        self.assertFalse(m._lock_file().exists())
        self.assertEqual(fixtures.NETWORK_ATTEMPTS, [])


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(ForgetCorruptCache)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if result.wasSuccessful() and result.testsRun == 1 and not result.skipped else 1)
