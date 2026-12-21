"""A retained migration backup must not masquerade as a live Markdown target."""
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import _env_guard  # noqa: F401,E402 - isolate before engine import
from _test_q13_sqlite_concurrency import m  # noqa: E402
from _test_q21_migrate_revert_integrity import BATCH, RevertIntegrity  # noqa: E402
from nevertwice import integrity, migrate  # noqa: E402


class BackupNotLive(unittest.TestCase):
    def test_backup_does_not_hide_a_broken_link_after_revert(self):
        owner = RevertIntegrity()
        owner.setUp()
        self.addCleanup(owner.doCleanups)
        target = next(iter(owner.paths))
        observer = m.write_typed_note(m.TYPE_FOLDER["pattern"],
                                      {"title": "backup link observer", "description": f"See [[{target}]]"},
                                      "nevertwice", "2026-01-01", [], "pattern")
        self.assertTrue(observer)
        before = integrity.check_store("nevertwice", links=True)
        self.assertFalse(any(f["subject"] == target for f in before["findings"]))
        result = migrate.revert(BATCH, dry_run=False)
        self.assertTrue(result["ok"], result)
        owner.assert_backups_preserve_moved_notes(result["backups"])
        after = integrity.check_store("nevertwice", links=True)
        self.assertTrue(any(f["law"] == "linkage" and f["subject"] == target for f in after["findings"]),
                        "A retained backup must not count as a resolvable live note")


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(BackupNotLive)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if result.wasSuccessful() and result.testsRun == 1 and not result.skipped else 1)
