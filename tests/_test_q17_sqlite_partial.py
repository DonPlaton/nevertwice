"""A failed incremental index publication must be reported as partial success."""
from pathlib import Path
import sqlite3
import sys
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import _env_guard  # noqa: F401,E402 - isolate before engine import
import _test_q13_sqlite_concurrency as fixtures  # noqa: E402
from _test_q13_sqlite_concurrency import api, index, m  # noqa: E402


class SQLitePartialPublication(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.SQLiteCacheConcurrency()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        self.assertIs(m._scale_index(), index)

    def failed_publication(self, target, marker):
        before_notes = set((m.VAULT / "Patterns").glob("*.md"))
        original = getattr(index, target)
        calls = []
        def fail_at_incremental_publication(*args, **kwargs):
            calls.append(args)
            # Canonical note creation may index its graph first. Fail the
            # later incremental graph update after the cache write instead.
            if target == "upsert_graph" and len(calls) == 1:
                return original(*args, **kwargs)
            raise sqlite3.OperationalError("Synthetic SQLite failure")
        with (patch.object(index, target, side_effect=fail_at_incremental_publication),
              patch.object(m, "git_autocommit")):
            with self.assertRaises(RuntimeError) as caught:
                api.remember(marker + " configuration", project=fixtures.PROJECT,
                             description="The " + marker + " runbook entry is durable.", embed=False)
        self.assertEqual(len(calls), 2 if target == "upsert_graph" else 1,
                         "The incremental publication must reach the injected failure")
        self.assertRegex(str(caught.exception).lower(), r"search|index")
        self.assertRegex(str(caught.exception).lower(), r"saved|written|persist")
        new_notes = set((m.VAULT / "Patterns").glob("*.md")) - before_notes
        self.assertEqual(len(new_notes), 1, "The canonical note must be preserved")
        stem = next(iter(new_notes)).stem
        m._forget_memo()
        self.assertIn(stem, m.load_embed_cache(), "The durable search cache must remain intact")
        self.assertFalse(m._lock_file().exists())
        self.assertEqual(fixtures.NETWORK_ATTEMPTS, [])
        return stem

    def test_failed_sqlite_upsert_is_not_reported_as_complete(self):
        before = fixtures.indexed_descriptions()
        stem = self.failed_publication("upsert", "willowledger-sqlite")
        self.assertEqual(fixtures.indexed_descriptions(), before)
        self.assertNotIn(stem, fixtures.indexed_descriptions())

    def test_failed_graph_upsert_is_not_reported_as_complete(self):
        stem = self.failed_publication("upsert_graph", "willowledger-graph")
        self.assertIn(stem, fixtures.indexed_descriptions(), "A completed row update must not be rolled back")


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(SQLitePartialPublication)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if result.wasSuccessful() and result.testsRun == 2 and not result.skipped else 1)
