"""A damaged migration ledger must never be silently replaced after moving notes."""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import _env_guard  # noqa: F401,E402 - isolate before engine import
from _test_q13_sqlite_concurrency import m  # noqa: E402
from _test_q21_migrate_revert_integrity import BATCH, RevertIntegrity  # noqa: E402
from nevertwice import migrate  # noqa: E402


class RevertLedgerCorruption(unittest.TestCase):
    def test_damaged_ledger_after_index_update_is_preserved_and_reported(self):
        owner = RevertIntegrity()
        owner.setUp()
        self.addCleanup(owner.doCleanups)
        original_sync = m.sync_scale_index
        bad = b"{ synthetic damaged ledger"
        def corrupt_after_sync(*args, **kwargs):
            result = original_sync(*args, **kwargs)
            migrate._ledger_path().write_bytes(bad)
            return result
        with patch.object(m, "sync_scale_index", side_effect=corrupt_after_sync) as sync:
            result = migrate.revert(BATCH, dry_run=False)
        sync.assert_called_once()
        self.assertFalse(result["ok"], result)
        self.assertEqual(migrate._ledger_path().read_bytes(), bad,
                         "Never replace an unreadable ledger with an empty one")
        owner.assert_backups_preserve_moved_notes(result["backups"])
        manifest = (m.VAULT / result["manifest"]).resolve()
        self.assertTrue(manifest.is_relative_to(m.VAULT.resolve()))
        saved = json.loads(manifest.read_text(encoding="utf8"))
        self.assertEqual(saved["batch"], BATCH)
        self.assertEqual({row["stem"] for row in saved["items"]}, set(owner.paths))
        self.assertFalse(m._lock_file().exists())


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(RevertLedgerCorruption)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if result.wasSuccessful() and result.testsRun == 1 and not result.skipped else 1)
