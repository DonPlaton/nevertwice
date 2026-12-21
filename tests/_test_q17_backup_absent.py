"""An orphan backup must not silently authorize incomplete search publication."""
from pathlib import Path
import json
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import _env_guard  # noqa: F401,E402 - isolate before engine import
import _test_q13_sqlite_concurrency as fixtures  # noqa: E402
from _test_q13_sqlite_concurrency import index, m  # noqa: E402


class AbsentPrimaryWithBackup(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.SQLiteCacheConcurrency()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        self.primary = m.EMBED_CACHE
        self.backup = self.primary.with_name(self.primary.name + ".bak")
        self.assertIsInstance(json.loads(self.backup.read_text(encoding="utf8")), dict)
        self.backup_bytes = self.backup.read_bytes()
        self.primary.unlink()
        m._journal_path().unlink()
        m._forget_memo()

    def test_write_does_not_automatically_replace_an_orphan_backup(self):
        self.assertTrue(m.acquire_lock(timeout_s=3))
        try:
            cache = m.load_embed_cache()
            entry = {"project": fixtures.PROJECT, "desc": "Orphan backup Q17"}
            cache["q17-orphan-backup"] = entry
            saved = m.save_embed_cache(cache, put={"q17-orphan-backup": entry})
            self.assertFalse(saved, "An unverified fallback must not become a confirmed new generation")
            self.assertFalse(self.primary.exists())
            self.assertFalse(m._journal_path().exists())
            self.assertEqual(self.backup.read_bytes(), self.backup_bytes)
        finally:
            m.release_lock()

    def test_rebuild_does_not_replace_sqlite_with_an_orphan_backup(self):
        previous_index = fixtures.indexed_descriptions()
        with self.assertRaises(RuntimeError):
            index.build()
        self.assertEqual(fixtures.indexed_descriptions(), previous_index)
        self.assertFalse(self.primary.exists())
        self.assertFalse(m._journal_path().exists())
        self.assertEqual(self.backup.read_bytes(), self.backup_bytes)
        self.assertFalse(m._lock_file().exists())


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(AbsentPrimaryWithBackup)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if result.wasSuccessful() and result.testsRun == 2 and not result.skipped else 1)
