"""A failed early graph write reports that the canonical note was already saved."""
from contextlib import redirect_stderr, redirect_stdout
import io
from pathlib import Path
import sqlite3
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import _env_guard  # noqa: F401,E402 - isolate before engine import
import _test_q13_sqlite_concurrency as fixtures  # noqa: E402
from _test_q13_sqlite_concurrency import api, index, m  # noqa: E402
from nevertwice import remember as remember_cli  # noqa: E402


class EarlyGraphFailure(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.SQLiteCacheConcurrency()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        self.before = set((m.VAULT / "Patterns").glob("*.md"))
        self.assertIs(m._scale_index(), index)

    def assert_note_preserved(self):
        new = set((m.VAULT / "Patterns").glob("*.md")) - self.before
        self.assertEqual(len(new), 1, "A canonical note saved before the failure must remain")
        self.assertFalse(m._lock_file().exists())
        self.assertEqual(fixtures.NETWORK_ATTEMPTS, [])

    def test_api_maps_early_graph_failure_to_clear_partial_result(self):
        failure = None
        with (patch.object(index, "upsert_graph", side_effect=sqlite3.OperationalError("Synthetic early graph failure")) as graph,
              patch.object(m, "embed_text", side_effect=AssertionError("No embedding after graph failure")) as embed,
              patch.object(m, "git_autocommit")):
            try:
                api.remember("willowledger early graph", project=fixtures.PROJECT,
                             description="The saved recovery detail.", embed=False)
            except Exception as exc:
                failure = exc
        graph.assert_called_once()
        embed.assert_not_called()
        self.assert_note_preserved()
        self.assertIsInstance(failure, RuntimeError, "The public API must report a clear partial outcome")
        self.assertRegex(str(failure).lower(), r"saved|written|persist")
        self.assertRegex(str(failure).lower(), r"search|index|graph")
        self.assertNotIn(str(m.VAULT), str(failure))

    def test_cli_handles_early_graph_failure_without_false_success(self):
        args = SimpleNamespace(title="willowledger early cli", project=fixtures.PROJECT,
                               type="pattern", desc="A saved recovery detail.", prevention="",
                               tags="", supersedes="")
        out, err = io.StringIO(), io.StringIO()
        raised, status = None, None
        with (patch.object(index, "upsert_graph", side_effect=sqlite3.OperationalError("Synthetic early graph failure")) as graph,
              patch.object(m, "embed_text", side_effect=AssertionError("No embedding after graph failure")) as embed,
              patch.object(m, "git_autocommit"), redirect_stdout(out), redirect_stderr(err)):
            try:
                status = remember_cli.do_remember(args)
            except Exception as exc:
                raised = exc
        graph.assert_called_once()
        embed.assert_not_called()
        self.assert_note_preserved()
        self.assertIsNone(raised, "CLI must handle the partial error rather than leaking an exception")
        self.assertNotEqual(status, 0)
        self.assertNotIn("lexically searchable now", out.getvalue().lower())
        self.assertRegex(err.getvalue().lower(), r"search|index|graph")
        self.assertNotIn(str(m.VAULT), err.getvalue())


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(EarlyGraphFailure)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if result.wasSuccessful() and result.testsRun == 2 and not result.skipped else 1)
