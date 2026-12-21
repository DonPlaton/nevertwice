"""Similarity alone must not remove independent facts or their provenance."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import _env_guard  # noqa: F401 - isolate all store paths before engine import

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "nevertwice"))
import memory_hook as m  # noqa: E402
from _sandbox import make_sandbox  # noqa: E402


class TwinPreservation(unittest.TestCase):
    def store(self):
        return make_sandbox(m, "twin_preservation_", offline=True)

    def write(self, title, desc, session, date="2026-11-15", prevention=""):
        stem = m.write_typed_note("Patterns", {"title": title, "description": desc,
                                  "prevention": prevention}, "fixture", date, ["test"],
                                  "pattern", session_stem_=session)
        self.assertTrue(stem)
        path = m.VAULT / "Patterns" / (stem + ".md")
        self.assertTrue(path.exists())
        return path

    def test_independent_candidates_remain_separate_in_both_orders(self):
        pairs = [
            (("Read timeout", "Read timeout is 30 seconds.", ""),
             ("Cache time to live", "Cache TTL is 30 seconds.", "")),
            (("Deployment rule", "Use redis.", ""),
             ("Deployment precaution", "Never use redis.", "")),
            (("Release procedure", "Deploy by Friday.", "Notify the customer first."),
             ("Release procedure update", "Deploy by Friday.", "Verify backups first.")),
            (("Timeout service A", "Timeout is 30 seconds.", ""),
             ("Timeout service B", "Timeout is 30 seconds.", "")),
        ]
        for pair in pairs:
            for first, second in (pair, pair[::-1]):
                with self.subTest(first=first[0], second=second[0]):
                    self.store()
                    with patch.object(m, "WRITE_DEDUP_SIM", 0):
                        old = self.write(first[0], first[1], "session_a", prevention=first[2])
                    original = old.read_bytes()
                    with patch.object(m, "WRITE_DEDUP_SIM", .8), patch.object(m, "_near_duplicate_paths", return_value=[old]):
                        new = self.write(second[0], second[1], "session_b", prevention=second[2])
                    self.assertTrue(old.exists(), "Similarity is not evidence of replacement")
                    self.assertEqual(old.read_bytes(), original)
                    self.assertNotEqual(old, new)
                    fm, _ = m._read_frontmatter(new.read_text(encoding="utf8"))
                    self.assertNotIn("session_a", fm.get("sources") or [])
                    self.assertNotIn(old.stem, fm.get("supersedes") or [])
                    self.assertEqual(int(fm.get("recurrence") or 1), 1)

    def test_untransferred_body_survives_even_when_primary_text_matches(self):
        self.store()
        folder = m.VAULT / "Patterns"
        folder.mkdir(exist_ok=True)
        old = folder / "2026-11-14-fixture-pattern-alias.md"
        old.write_text(m.fm_block({"date": "2026-11-14", "project": "fixture", "type": "pattern",
                                  "tags": ["test"]}) + "\n\n# Shared rule\n\nKeep X.\n\nAdditional condition: only for local builds.\n", encoding="utf8")
        original = old.read_bytes()
        with patch.object(m, "WRITE_DEDUP_SIM", .8), patch.object(m, "_near_duplicate_paths", return_value=[old]):
            self.write("Shared rule", "Keep X.", "new_session")
        self.assertTrue(old.exists())
        self.assertEqual(old.read_bytes(), original)

    def test_multiple_candidates_do_not_overflow_shared_provenance_cap(self):
        self.store()
        folder = m.VAULT / "Patterns"
        folder.mkdir(exist_ok=True)
        old = []
        expected = set()
        for index in range(2):
            sources = [f"source_{index}_{n}" for n in range(20)]
            expected.update(sources)
            path = folder / f"2026-11-14-fixture-pattern-alias-{index}.md"
            path.write_text(m.fm_block({"date": "2026-11-14", "project": "fixture", "type": "pattern",
                                       "tags": ["test"], "sources": sources, "recurrence": 20}) +
                            "\n\n# Shared rule\n\nKeep X.\n", encoding="utf8")
            old.append(path)
        with patch.object(m, "WRITE_DEDUP_SIM", .8), patch.object(m, "_near_duplicate_paths", return_value=old):
            new = self.write("Shared rule", "Keep X.", "new_session")
        actual = set()
        for path in [new, *old]:
            if path.exists():
                fm, _ = m._read_frontmatter(path.read_text(encoding="utf8"))
                actual.update(fm.get("sources") or [])
        self.assertLessEqual(expected | {"new_session"}, actual)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(TwinPreservation)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(0 if result.wasSuccessful() and result.testsRun == 3 and not result.skipped else 1)
