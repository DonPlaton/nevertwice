"""Structured failure reports for embedding maintenance."""
from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "tests" / "_env_guard.py").is_file())
sys.path[:0] = [str(ROOT / "tests"), str(ROOT / "nevertwice"), str(ROOT)]
import _env_guard  # noqa: E402,F401
import memory_hook as m  # noqa: E402
import sandbox_guard  # noqa: E402
import store_version as sv  # noqa: E402


class RebuildMaintenanceReports(unittest.TestCase):
    def setUp(self):
        previous_vault, previous_projects = m.VAULT, m.PROJECTS_ROOT
        temp = tempfile.TemporaryDirectory(prefix="nwtest_maint_reports_")
        self.addCleanup(temp.cleanup)
        self.vault = Path(temp.name).resolve()

        def restore():
            m.PROJECTS_ROOT = previous_projects
            m._rebase_vault(previous_vault)

        self.addCleanup(restore)
        m.PROJECTS_ROOT = self.vault / "transcripts"
        m._rebase_vault(self.vault)
        sandbox_guard.verify_no_live_paths()
        (self.vault / "guards.json").write_text("[]\n", encoding="utf-8")

        available = patch.object(m, "embedder_available", return_value=True)
        self.addCleanup(available.stop)
        available.start()
        embed = patch.object(m, "embed_text", side_effect=AssertionError("Unexpected embedding"))
        self.addCleanup(embed.stop)
        self.embed = embed.start()

    def test_missing_embed_worker_returns_structured_embedding_failure(self):
        # A None entry makes both bare import and importlib.import_module fail.
        with patch.dict(sys.modules, {"embed_index": None}):
            try:
                result = sv.rebuild(self.vault, dry_run=False, include_embeddings=True)
            except ImportError as exc:
                self.fail(f"Embedding worker import leaked {type(exc).__name__} instead of a failure report")
        self.embed.assert_not_called()
        self.assertIs(result["ok"], False, result)
        self.assertTrue(any("embed" in step.lower() and "fail" in step.lower()
                            for step in result["rebuilt"]), result)

    def test_busy_refusal_preserves_ledger_and_digest_report_fields(self):
        with patch.object(m, "acquire_lock", return_value=False) as acquire:
            result = sv.rebuild(self.vault, dry_run=False, include_embeddings=True)
        acquire.assert_called_once()
        self.embed.assert_not_called()
        self.assertIs(result["ok"], False, result)
        self.assertIsInstance(result.get("preserved"), list, result)
        self.assertIn("guards.json", result["preserved"], result)
        self.assertIsInstance(result.get("digest"), dict, result)


if __name__ == "__main__":
    try:
        unittest.main(verbosity=2)
    except SystemExit as status:
        sys.exit(status.code)
