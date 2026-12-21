"""An unavailable retirement directory fails only the affected note."""

from copy import deepcopy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
ROOT = next(parent for parent in HERE.parents if (parent / "tests" / "_env_guard.py").is_file())
sys.path.insert(0, str(ROOT / "tests"))
import _env_guard  # noqa: F401,E402 - isolate before engine imports
import _test_principles_retirement_rebuild as fixture  # noqa: E402


m = fixture.m


class RetirementDirectoryFailure(unittest.TestCase):
    def test_blocked_archive_directory_preserves_source_and_retires_other_type(self):
        store = fixture.RetirementRebuild()
        self.addCleanup(store.doCleanups)
        store.setUp()
        blocked = store.write_note(m.UNIVERSAL_PROJECT, "Obstructed portable review")
        with store.lease():
            title = "Independent retired mistake"
            desc = "A separate rule whose sources disappeared."
            stem = m.write_typed_note("Mistakes", {"title": title, "description": desc},
                                      m.UNIVERSAL_PROJECT, fixture.OLDER_DAY, [], "mistake")
            self.assertTrue(stem)
            self.assertTrue(m.register_note_text([(stem, "mistake", m.UNIVERSAL_PROJECT, title, desc, "")]))
        unblocked = store.vault / "Mistakes" / f"{stem}.md"
        expected_archive = unblocked.parent / "Archive" / "Superseded" / unblocked.name
        blocked_bytes, unblocked_bytes = blocked.read_bytes(), unblocked.read_bytes()
        obstruction = blocked.parent / "Archive" / "Superseded"
        obstruction.parent.mkdir(exist_ok=True)
        obstruction_bytes = b"Existing file prevents creating the retirement directory.\n"
        obstruction.write_bytes(obstruction_bytes)
        self.assertTrue(obstruction.is_file())
        before = deepcopy(m.load_embed_cache())
        self.assertEqual(set(before), {blocked.stem, unblocked.stem})
        rows_before = store.rows()
        self.assertEqual({row[0] for row in rows_before["notes"]}, set(before))

        result = None
        escaped = None
        with patch.object(m, "log", wraps=m.log) as log:
            try:
                result = fixture.principles.promote(apply=True)
            except OSError as exc:
                escaped = exc

        self.assertFalse(m._lock_file().exists())
        self.assertEqual(blocked.read_bytes(), blocked_bytes)
        self.assertEqual(obstruction.read_bytes(), obstruction_bytes)
        self.assertEqual(list(blocked.parent.rglob(blocked.name)), [blocked])
        m._forget_memo()
        after = m.load_embed_cache()
        self.assertEqual(after[blocked.stem], before[blocked.stem])
        self.assertIsNone(escaped, "Preparing a blocked retirement directory must not abort promotion")
        self.assertTrue(any(blocked.name in entry.args[0] and "retire failed" in entry.args[0].lower()
                            for entry in log.call_args_list), "The affected source must be diagnosed")
        self.assertEqual((result["retired"], result["retired_stems"]), (1, [unblocked.stem]))
        self.assertFalse(unblocked.exists())
        self.assertEqual(expected_archive.read_bytes(), unblocked_bytes)
        self.assertEqual(after, {blocked.stem: before[blocked.stem]})
        self.assertEqual(store.rows(), {table: [row for row in rows if row[0] != unblocked.stem]
                                       for table, rows in rows_before.items()})


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(RetirementDirectoryFailure)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(not (result.wasSuccessful() and result.testsRun == 1 and not result.skipped))
