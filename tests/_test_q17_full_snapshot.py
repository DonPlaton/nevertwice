"""Q17: full writes and re-embedding must not overwrite an incomplete generation."""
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
from nevertwice import embed_index  # noqa: E402


class FullSnapshotSafety(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.SQLiteCacheConcurrency()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)

    def damage_primary(self):
        self.primary = m.EMBED_CACHE
        self.backup = self.primary.with_name(self.primary.name + ".bak")
        self.assertIsInstance(json.loads(self.backup.read_text(encoding="utf8")), dict)
        self.primary.write_bytes(b"intentionally malformed primary")
        header = {"journal": 1, "base": m._snapshot_base()}
        m._journal_path().write_text(json.dumps(header) + "\n", encoding="utf8")
        m._forget_memo()

    def damage_journal(self):
        self.primary = m.EMBED_CACHE
        self.backup = self.primary.with_name(self.primary.name + ".bak")
        header = {"journal": 1, "base": m._snapshot_base()}
        journal = (json.dumps(header) + "\n").encode()
        journal += b'{bad-entry}\n{"put":"later","rec":{"project":"nevertwice"}}\n'
        m._journal_path().write_bytes(journal)
        m._forget_memo()

    def bytes_before(self):
        return self.primary.read_bytes(), self.backup.read_bytes(), m._journal_path().read_bytes()

    def check_full_save_rejected(self):
        before = self.bytes_before()
        self.assertTrue(m.acquire_lock(timeout_s=3))
        try:
            cache = m.load_embed_cache()
            cache["q17-full-write"] = {"project": fixtures.PROJECT, "desc": "Not yet confirmed"}
            saved = m.save_embed_cache(cache)
            self.assertFalse(saved, "An incomplete generation must not be acknowledged by full save")
            self.assertEqual(self.bytes_before(), before, "Existing generations and journal must be preserved")
        finally:
            m.release_lock()
        self.assertFalse(m._lock_file().exists())

    def test_full_save_refuses_corrupt_primary(self):
        self.damage_primary()
        self.check_full_save_rejected()

    def test_full_save_refuses_corrupt_middle_journal(self):
        self.damage_journal()
        self.check_full_save_rejected()

    def test_reembed_stops_before_model_and_keeps_evidence(self):
        self.damage_primary()
        before = self.bytes_before()
        failure = None
        self.assertTrue(m.acquire_lock(timeout_s=3))
        try:
            with patch.object(m, "embed_text", side_effect=AssertionError("Embedding must not start")) as embed:
                try:
                    embed_index._run_embed(True)
                except Exception as exc:
                    failure = exc
            self.assertIsInstance(failure, RuntimeError, "Re-embedding must report the unsafe generation")
            embed.assert_not_called()
            self.assertEqual(self.bytes_before(), before)
        finally:
            m.release_lock()
        self.assertFalse(m._lock_file().exists())
        self.assertEqual(fixtures.NETWORK_ATTEMPTS, [])


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(FullSnapshotSafety)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if result.wasSuccessful() and result.testsRun == 3 and not result.skipped else 1)
