"""Applied rebuild uses its resolved vault for fresh artifacts and its raw label in JSON."""
from __future__ import annotations

from contextlib import closing, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "tests" / "_env_guard.py").is_file())
sys.path[:0] = [str(ROOT / "tests"), str(ROOT / "nevertwice"), str(ROOT)]
import _env_guard  # noqa: E402,F401
import memory_hook as m  # noqa: E402
import store_version as sv  # noqa: E402


class RebuildVaultAlias(unittest.TestCase):
    def applied(self, vault: Path) -> dict:
        argv = ["nevertwice-store", "--vault", str(vault), "--rebuild", "--apply", "--json"]
        output = StringIO()
        with patch.object(sys, "argv", argv), redirect_stdout(output):
            status = sv.main()
        self.assertEqual(status, 0, output.getvalue())
        report = json.loads(output.getvalue())
        self.assertIs(report["ok"], True, report)
        self.assertEqual(report["vault"], str(vault), report)
        return report

    def test_applied_aliased_vault_rebuilds_fresh_and_reports_original_path(self):
        configured = m.VAULT
        with tempfile.TemporaryDirectory(prefix="nwtest_maint_alias_") as directory:
            target = Path(directory).resolve() / "B"
            target.mkdir()
            self.assertEqual(Path(configured).resolve(), Path(_env_guard._TMP_HOME).resolve())
            missing = target.parent / "missing"
            alias = missing / ".." / target.name
            self.assertFalse(missing.exists())
            self.assertEqual(alias.resolve(), target)

            stem = "pattern-2026-01-14-audit-alias"
            note = target / "Patterns" / (stem + ".md")
            note.parent.mkdir()
            note.write_text("# Alias fixture\n\n## Description\n\nCanonical note.\n", encoding="utf-8")
            m._rebase_vault(target)
            try:
                self.assertTrue(m.acquire_lock(timeout_s=2))
                try:
                    self.assertTrue(m.save_embed_cache({
                        stem: {"ntype": "pattern", "project": "audit", "title": "Alias fixture",
                               "desc": "Canonical note.", "prevention": "", "vec": [1.0, 0.0]}}))
                finally:
                    m.release_lock()
            finally:
                m._rebase_vault(configured)

            db = target / ".index.sqlite"
            index = target / "Index.md"
            first = self.applied(target)
            clean_bytes = (db.read_bytes(), index.read_bytes())
            second = self.applied(target)
            self.assertEqual((db.read_bytes(), index.read_bytes()), clean_bytes)
            self.assertEqual(second["digest"], first["digest"])
            self.assertTrue(all(first["digest"].values()), first)

            with closing(sqlite3.connect(db)) as connection:
                connection.execute("CREATE TABLE previous_build_history (value TEXT)")
                connection.execute("INSERT INTO previous_build_history VALUES ('stale')")
                connection.commit()
            index.write_bytes(b"An index that requires replacement.\n")
            self.assertNotEqual(db.read_bytes(), clean_bytes[0])

            report = self.applied(alias)
            self.assertEqual(m.VAULT, configured)
            failures = {
                "removed": set(report["removed"]) != {".index.sqlite", "Index.md"},
                "digest": report["digest"] != first["digest"],
                "sqlite_bytes": db.read_bytes() != clean_bytes[0],
                "lexical_bytes": index.read_bytes() != clean_bytes[1],
            }
            self.assertFalse(any(failures.values()), (failures, report))


if __name__ == "__main__":
    try:
        unittest.main(verbosity=2)
    except SystemExit as status:
        sys.exit(status.code)
