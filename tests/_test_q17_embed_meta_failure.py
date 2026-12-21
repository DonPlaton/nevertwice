"""Failure to persist embedding-space metadata must be a partial result."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import _env_guard  # noqa: F401,E402 - isolate before engine import
import _test_q13_sqlite_concurrency as fixtures  # noqa: E402
from _test_q13_sqlite_concurrency import api, m  # noqa: E402


class EmbedMetadataFailure(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.SQLiteCacheConcurrency()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)

    def test_metadata_write_failure_reports_partial_and_preserves_canonical_note(self):
        m.save_embed_meta({"model": "q17-foreign-embedding-space", "prefixed": False})
        meta = m.EMBED_META
        backup = meta.with_name(meta.name + ".bak")
        before_meta = meta.read_bytes(), backup.read_bytes()
        before_notes = set((m.VAULT / "Patterns").glob("*.md"))
        actual_save = m._save_json_generations
        calls = []
        def fail_only_metadata(path, *args, **kwargs):
            if Path(path) == meta:
                calls.append("metadata")
                raise OSError("Synthetic metadata write failure")
            return actual_save(path, *args, **kwargs)
        failure = None
        with (patch.object(m, "_save_json_generations", fail_only_metadata),
              patch.object(m, "embed_text", return_value=[0.25, 0.5]),
              patch.object(m, "git_autocommit")):
            try:
                api.remember("willowledger metadata failure", project=fixtures.PROJECT,
                             description="A saved runbook detail.", embed=True)
            except Exception as exc:
                failure = exc
        self.assertTrue(calls, "The metadata write must reach the injected failure")
        self.assertIsInstance(failure, RuntimeError, "Metadata failure must not return full success")
        self.assertRegex(str(failure).lower(), r"search|index")
        self.assertEqual((meta.read_bytes(), backup.read_bytes()), before_meta)
        self.assertEqual(len(set((m.VAULT / "Patterns").glob("*.md")) - before_notes), 1)
        self.assertFalse(m._lock_file().exists())
        self.assertEqual(fixtures.NETWORK_ATTEMPTS, [])


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(EmbedMetadataFailure)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if result.wasSuccessful() and result.testsRun == 1 and not result.skipped else 1)
