"""Maintenance must not treat an incomplete cache as safe input for changes."""
from pathlib import Path
import json
import sys
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import _env_guard  # noqa: F401,E402 - isolate before engine import
import _test_q13_sqlite_concurrency as fixtures  # noqa: E402
from _test_q13_sqlite_concurrency import m  # noqa: E402
from nevertwice import consolidate_memory  # noqa: E402


class MaintenanceSafety(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.SQLiteCacheConcurrency()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)

    def test_apply_stops_before_changing_notes_or_running_models_on_corrupt_cache(self):
        primary = m.EMBED_CACHE
        backup = primary.with_name(primary.name + ".bak")
        self.assertIsInstance(json.loads(backup.read_text(encoding="utf8")), dict)
        primary.write_bytes(b"intentionally malformed primary")
        header = {"journal": 1, "base": m._snapshot_base()}
        m._journal_path().write_text(json.dumps(header) + "\n", encoding="utf8")
        m._forget_memo()
        before_cache = primary.read_bytes(), backup.read_bytes(), m._journal_path().read_bytes()
        before_notes = {p: p.read_bytes() for p in (m.VAULT / "Patterns").glob("*.md")}
        failure = None
        self.assertTrue(m.acquire_lock(timeout_s=3))
        try:
            with (patch.object(m, "embed_text", side_effect=AssertionError("Embedding must not start")) as embed,
                  patch.object(m, "generate_json", side_effect=AssertionError("Extraction must not start")) as generate,
                  patch.object(m, "embed_cache_usable", side_effect=AssertionError("Unsafe cache reached maintenance")) as next_stage,
                  patch.object(m, "git_autocommit")):
                try:
                    consolidate_memory._run_consolidation(True, "APPLY", False)
                except Exception as exc:
                    failure = exc
            self.assertIsInstance(failure, RuntimeError, "Maintenance must report an incomplete cache")
            embed.assert_not_called()
            generate.assert_not_called()
            next_stage.assert_not_called()
            self.assertEqual((primary.read_bytes(), backup.read_bytes(), m._journal_path().read_bytes()), before_cache)
            self.assertEqual({p: p.read_bytes() for p in (m.VAULT / "Patterns").glob("*.md")}, before_notes)
        finally:
            m.release_lock()
        self.assertFalse(m._lock_file().exists())
        self.assertEqual(fixtures.NETWORK_ATTEMPTS, [])


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(MaintenanceSafety)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if result.wasSuccessful() and result.testsRun == 1 and not result.skipped else 1)
