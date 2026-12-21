"""Q21: migration revert preserves source notes and reports incomplete publication."""
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import threading
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import _env_guard  # noqa: F401,E402 - isolate before engine import
import _test_q13_sqlite_concurrency as fixtures  # noqa: E402
from _test_q13_sqlite_concurrency import index, m  # noqa: E402
from nevertwice import migrate  # noqa: E402

BATCH = "q21-synthetic-batch"


class RevertIntegrity(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.SQLiteCacheConcurrency()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        self.paths = {}
        for title in ("migration alpha", "migration beta"):
            stem = m.write_typed_note(m.TYPE_FOLDER["pattern"],
                                      {"title": title, "description": "synthetic import"},
                                      fixtures.PROJECT, "2000-01-01", [], "pattern")
            self.assertTrue(m.register_note_text([(stem, "pattern", fixtures.PROJECT, title, "synthetic import", "")]))
            rec = {"source": "fixture", "author": "fixture", "created": "2000-01-01", "ref": title}
            self.assertTrue(migrate._stamp(stem, rec, BATCH))
            path = m.VAULT / "Patterns" / (stem + ".md")
            self.paths[stem] = (path, path.read_bytes())
        migrate._ledger_save([{"id": BATCH, "stems": list(self.paths), "source": "fixture"}])
        self.before_ledger = migrate._ledger_path().read_bytes()
        self.before_index = fixtures.indexed_descriptions()

    def pending(self):
        entries = [entry for entry in migrate._ledger_load() if entry["id"] == BATCH]
        self.assertEqual(len(entries), 1)
        pending = entries[0].get("revert_pending")
        self.assertIsInstance(pending, dict, "An incomplete operation must remain in the ledger")
        return pending

    def backup_map(self, items):
        found = {}
        for item in items:
            path = (m.VAULT / item["backup"]).resolve()
            self.assertTrue(path.is_relative_to(m.VAULT.resolve()))
            self.assertNotEqual(path.parent, m.VAULT / "Patterns")
            found[item["stem"]] = path
        return found

    def assert_backups_preserve_moved_notes(self, items):
        backups = self.backup_map(items)
        for stem, (source, raw) in self.paths.items():
            self.assertIn(stem, backups)
            if not source.exists():
                self.assertTrue(backups[stem].is_file(), stem)
                self.assertEqual(backups[stem].read_bytes(), raw)
            else:
                self.assertEqual(source.read_bytes(), raw)

    def assert_retry_refused_without_mutation(self):
        before = migrate._ledger_path().read_bytes()
        result = migrate.revert(BATCH, dry_run=False)
        self.assertFalse(result["ok"])
        self.assertEqual(migrate._ledger_path().read_bytes(), before)
        self.assertFalse(m._lock_file().exists())

    def test_success_preserves_backup_bytes_and_removes_search_entries(self):
        result = migrate.revert(BATCH, dry_run=False)
        self.assertTrue(result["ok"], result)
        self.assertEqual(set(result["removed"]), set(self.paths))
        self.assert_backups_preserve_moved_notes(result["backups"])
        self.assertTrue(all(not path.exists() for path, _ in self.paths.values()))
        self.assertFalse(any(entry["id"] == BATCH for entry in migrate._ledger_load()))
        m._forget_memo()
        self.assertFalse(set(self.paths) & m.load_embed_cache().keys())
        self.assertFalse(set(self.paths) & fixtures.indexed_descriptions().keys())
        self.assertFalse(m._lock_file().exists())
        self.assertEqual(fixtures.NETWORK_ATTEMPTS, [])

    def test_cache_failure_retains_backup_and_pending_batch(self):
        with patch.object(m, "save_embed_cache", return_value=False) as fail:
            result = migrate.revert(BATCH, dry_run=False)
        fail.assert_called_once()
        self.assertFalse(result["ok"], result)
        pending = self.pending()
        self.assert_backups_preserve_moved_notes(pending["items"])
        self.assertEqual(fixtures.indexed_descriptions(), self.before_index)
        self.assertIsNone(m._EMBED_CACHE_MEMO["data"])
        self.assert_retry_refused_without_mutation()

    def test_sqlite_failure_retains_backup_and_pending_batch(self):
        with patch.object(index, "delete", side_effect=sqlite3.OperationalError("synthetic Q21 failure")) as fail:
            result = migrate.revert(BATCH, dry_run=False)
        fail.assert_called_once()
        self.assertFalse(result["ok"], result)
        pending = self.pending()
        self.assert_backups_preserve_moved_notes(pending["items"])
        self.assertEqual(fixtures.indexed_descriptions(), self.before_index)
        m._forget_memo()
        self.assertFalse(set(self.paths) & m.load_embed_cache().keys())
        self.assert_retry_refused_without_mutation()

    def test_corrupt_cache_refuses_before_any_note_or_ledger_change(self):
        m.EMBED_CACHE.write_bytes(b"intentionally malformed primary")
        m._forget_memo()
        damaged = (m.EMBED_CACHE.read_bytes(), m._journal_path().read_bytes())
        result = migrate.revert(BATCH, dry_run=False)
        self.assertFalse(result["ok"], result)
        self.assertEqual(migrate._ledger_path().read_bytes(), self.before_ledger)
        self.assertEqual((m.EMBED_CACHE.read_bytes(), m._journal_path().read_bytes()), damaged)
        for path, raw in self.paths.values():
            self.assertEqual(path.read_bytes(), raw)
        self.assertFalse(m._lock_file().exists())

    def test_pending_ledger_failure_does_not_move_any_note(self):
        with patch.object(migrate, "_ledger_save", side_effect=OSError("synthetic pending failure")):
            result = migrate.revert(BATCH, dry_run=False)
        self.assertFalse(result["ok"], result)
        self.assertEqual(migrate._ledger_path().read_bytes(), self.before_ledger)
        for path, raw in self.paths.values():
            self.assertEqual(path.read_bytes(), raw)
        self.assertEqual(fixtures.indexed_descriptions(), self.before_index)
        self.assertFalse(m._lock_file().exists())

    def test_failed_second_move_preserves_each_note_and_stops(self):
        paths = [entry[0] for entry in self.paths.values()]
        replace = os.replace
        def fail_second(src, dst):
            if Path(src) == paths[1]:
                raise OSError("synthetic second move failure")
            return replace(src, dst)
        with patch.object(os, "replace", side_effect=fail_second):
            result = migrate.revert(BATCH, dry_run=False)
        self.assertFalse(result["ok"], result)
        pending = self.pending()
        self.assertFalse(paths[0].exists())
        self.assertTrue(paths[1].exists())
        self.assert_backups_preserve_moved_notes(pending["items"])
        self.assertEqual(fixtures.indexed_descriptions(), self.before_index)
        self.assert_retry_refused_without_mutation()

    def test_final_ledger_failure_keeps_pending_and_backups(self):
        real_save = migrate._ledger_save
        saves = []
        def fail_final(entries):
            saves.append(1)
            if len(saves) == 2:
                raise OSError("synthetic final ledger failure")
            return real_save(entries)
        with patch.object(migrate, "_ledger_save", side_effect=fail_final):
            result = migrate.revert(BATCH, dry_run=False)
        self.assertFalse(result["ok"], result)
        self.assertEqual(len(saves), 2)
        pending = self.pending()
        self.assert_backups_preserve_moved_notes(pending["items"])
        m._forget_memo()
        self.assertFalse(set(self.paths) & m.load_embed_cache().keys())
        self.assertFalse(set(self.paths) & fixtures.indexed_descriptions().keys())
        self.assert_retry_refused_without_mutation()

    def test_interruption_mid_move_keeps_pending_and_preserves_notes(self):
        paths = [entry[0] for entry in self.paths.values()]
        replace = os.replace
        def interrupt_second(src, dst):
            if Path(src) == paths[1]:
                raise KeyboardInterrupt("synthetic interruption")
            return replace(src, dst)
        with patch.object(os, "replace", side_effect=interrupt_second):
            with self.assertRaises(KeyboardInterrupt):
                migrate.revert(BATCH, dry_run=False)
        pending = self.pending()
        self.assertFalse(paths[0].exists())
        self.assertTrue(paths[1].exists())
        self.assert_backups_preserve_moved_notes(pending["items"])
        self.assertFalse(m._lock_file().exists())
        self.assert_retry_refused_without_mutation()

    def test_abrupt_process_exit_preserves_pending_and_note_bytes(self):
        paths = [entry[0] for entry in self.paths.values()]
        child = subprocess.run([sys.executable, "-B", str(HERE / "_q21_revert_crash_child.py"),
                                str(self.fixture.vault), BATCH, str(paths[1])],
                               capture_output=True, text=True, timeout=20)
        self.assertEqual(child.returncode, 77, child.stdout + child.stderr)
        pending = self.pending()
        self.assertFalse(paths[0].exists())
        self.assertTrue(paths[1].exists())
        self.assert_backups_preserve_moved_notes(pending["items"])
        self.assert_retry_refused_without_mutation()
        self.assertEqual(fixtures.NETWORK_ATTEMPTS, [])

    def test_real_competing_process_prevents_revert(self):
        child = subprocess.Popen([sys.executable, "-B", str(HERE / "_q21_lock_child.py"), str(self.fixture.vault)],
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        def cleanup():
            if child.poll() is None:
                child.communicate("release\n", timeout=10)
        self.addCleanup(cleanup)
        line = []
        ready = threading.Event()
        def read_ready():
            line.append(child.stdout.readline())
            ready.set()
        threading.Thread(target=read_ready, daemon=True).start()
        self.assertTrue(ready.wait(10), "The owned child did not announce the vault lock")
        self.assertEqual(line, ["READY\n"])
        real_acquire = m.acquire_lock
        with patch.object(m, "acquire_lock", side_effect=lambda **kwargs: real_acquire(timeout_s=0.2)):
            result = migrate.revert(BATCH, dry_run=False)
        self.assertFalse(result["ok"], result)
        self.assertEqual(migrate._ledger_path().read_bytes(), self.before_ledger)
        for path, raw in self.paths.values():
            self.assertEqual(path.read_bytes(), raw)
        self.assertEqual(fixtures.indexed_descriptions(), self.before_index)
        out, err = child.communicate("release\n", timeout=10)
        self.assertEqual(child.returncode, 0, out + err)
        self.assertFalse(m._lock_file().exists())
        self.assertEqual(fixtures.NETWORK_ATTEMPTS, [])


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(RevertIntegrity)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if result.wasSuccessful() and result.testsRun == 10 and not result.skipped else 1)
