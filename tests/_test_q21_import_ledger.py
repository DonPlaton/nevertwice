"""Import must not overwrite a damaged ledger or report incomplete provenance as success."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import _env_guard  # noqa: F401,E402 - isolate before engine import
import _test_q13_sqlite_concurrency as fixtures  # noqa: E402
from _test_q13_sqlite_concurrency import api, m  # noqa: E402
from nevertwice import migrate  # noqa: E402


class ImportLedgerIntegrity(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.SQLiteCacheConcurrency()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        self.export = self.fixture.vault / "q21-import-export.json"
        self.export.write_text("[]", encoding="utf8")
        self.record = migrate.record("q21 import ledger note", source="generic", description="synthetic")
        self.before_notes = set((m.VAULT / "Patterns").glob("*.md"))

    def import_with(self, **patches):
        with (patch.dict(migrate.PARSERS, {"generic": lambda p: [self.record]}),
              patch.object(m, "embed_text", return_value=None), patch.object(m, "git_autocommit")):
            return migrate.apply("generic", self.export, fixtures.PROJECT)

    def test_corrupt_ledger_is_preserved_before_any_import_write(self):
        bad = b"{ synthetic damaged import ledger"
        migrate._ledger_path().write_bytes(bad)
        with patch.object(api, "remember_lessons_aligned", wraps=api.remember_lessons_aligned) as writer:
            result = self.import_with()
        self.assertFalse(result["ok"], result)
        writer.assert_not_called()
        self.assertEqual(migrate._ledger_path().read_bytes(), bad)
        self.assertEqual(set((m.VAULT / "Patterns").glob("*.md")), self.before_notes)
        self.assertFalse(m._lock_file().exists())

    def test_corruption_during_import_is_not_overwritten_and_partial_note_is_reported(self):
        migrate._ledger_save([])
        bad = b"{ damaged after the note was written"
        real_stamp = migrate._stamp
        def stamp_and_corrupt(*args):
            result = real_stamp(*args)
            migrate._ledger_path().write_bytes(bad)
            return result
        with patch.object(migrate, "_stamp", side_effect=stamp_and_corrupt):
            result = self.import_with()
        self.assertFalse(result["ok"], result)
        self.assertEqual(migrate._ledger_path().read_bytes(), bad)
        self.assertEqual(len(result["partial_stems"]), 1)
        self.assertTrue((m.VAULT / "Patterns" / (result["partial_stems"][0] + ".md")).is_file())
        self.assertFalse(m._lock_file().exists())

    def test_failed_provenance_stamp_reports_partial_import(self):
        migrate._ledger_save([])
        before = migrate._ledger_path().read_bytes()
        with patch.object(migrate, "_stamp", return_value=False) as stamp:
            result = self.import_with()
        stamp.assert_called_once()
        self.assertFalse(result["ok"], result)
        self.assertEqual(migrate._ledger_path().read_bytes(), before)
        self.assertEqual(len(result["partial_stems"]), 1)
        self.assertTrue((m.VAULT / "Patterns" / (result["partial_stems"][0] + ".md")).is_file())
        self.assertFalse(m._lock_file().exists())
        self.assertEqual(fixtures.NETWORK_ATTEMPTS, [])


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(ImportLedgerIntegrity)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if result.wasSuccessful() and result.testsRun == 3 and not result.skipped else 1)
