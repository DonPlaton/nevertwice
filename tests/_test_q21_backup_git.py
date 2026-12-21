"""Default vault Git rules must retain migration backup files and their manifest."""
from pathlib import Path
import subprocess
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import _env_guard  # noqa: F401,E402 - isolate before engine import
from _test_q13_sqlite_concurrency import m  # noqa: E402
from _test_q21_migrate_revert_integrity import BATCH, RevertIntegrity  # noqa: E402
from nevertwice import migrate  # noqa: E402


class BackupGit(unittest.TestCase):
    def test_default_gitignore_keeps_backups_and_manifest(self):
        owner = RevertIntegrity()
        owner.setUp()
        self.addCleanup(owner.doCleanups)
        empty_template = owner.fixture.vault / "empty-git-template"
        empty_template.mkdir()
        init = subprocess.run(["git", "-c", f"init.templateDir={empty_template}", "-C", str(m.VAULT),
                               "init", "--quiet"], capture_output=True, text=True, timeout=15)
        self.assertEqual(init.returncode, 0, init.stdout + init.stderr)
        m._ensure_vault_gitignore()
        control = subprocess.run(["git", "-C", str(m.VAULT), "check-ignore", "control.bak"],
                                 capture_output=True, text=True, timeout=15)
        self.assertEqual(control.returncode, 0, "The ignore-rule positive control must work")
        result = migrate.revert(BATCH, dry_run=False)
        self.assertTrue(result["ok"], result)
        for path in [item["backup"] for item in result["backups"]] + [result["manifest"]]:
            with self.subTest(path=path):
                self.assertTrue((m.VAULT / path).is_file())
                check = subprocess.run(["git", "-C", str(m.VAULT), "check-ignore", path],
                                       capture_output=True, text=True, timeout=15)
                self.assertEqual(check.returncode, 1, check.stdout + check.stderr)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(BackupGit)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if result.wasSuccessful() and result.testsRun == 1 and not result.skipped else 1)
