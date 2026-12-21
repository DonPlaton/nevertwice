"""Repeated supported multiline payloads must not multiply session notes."""
import unittest

import _env_guard  # noqa: F401 - before the shared isolated fixture
from _test_same_session_note_preservation import SameSessionPreservation, m


class MultilineRetry(unittest.TestCase):
    def setUp(self):
        self.fixture = SameSessionPreservation()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def repeat(self, description, prevention):
        stems = [self.fixture.write(description, prevention) for _ in range(3)]
        self.assertEqual(len(set(stems)), 1, stems)
        paths = list((m.VAULT / "Patterns").glob("*.md"))
        self.assertEqual(len(paths), 1)
        text = paths[0].read_text(encoding="utf8")
        self.assertIn(description, text)
        if prevention:
            self.assertIn(prevention, text)
        rec = m.load_embed_cache()[stems[0]]
        self.assertEqual(rec["desc"], description)
        self.assertEqual(rec["prevention"], prevention)

    def test_description_newlines_and_blank_lines(self):
        self.repeat("First rule.\nSecond rule.\n\nThird paragraph.", "")

    def test_prevention_newlines_and_blank_lines(self):
        self.repeat("Retry policy.", "First safeguard.\nSecond safeguard.\n\nThird safeguard.")

    def test_literal_metadata_example_in_description(self):
        self.repeat("The output format is:\n\n**Project:** [[fixture]]\n**Date:** 2026-11-15\n\nKeep this example.", "")

    def test_literal_prevention_example_is_not_a_prevention_field(self):
        self.repeat("Example:\n\n**Prevention:** Do X.\n\nThis is quoted syntax.", "")

    def test_changed_continuation_is_preserved_separately(self):
        first = self.fixture.write("Shared introduction.\nRule A.")
        second = self.fixture.write("Shared introduction.\nRule B.")
        self.assertNotEqual(first, second)
        cache = m.load_embed_cache()
        self.assertEqual(cache[first]["desc"], "Shared introduction.\nRule A.")
        self.assertEqual(cache[second]["desc"], "Shared introduction.\nRule B.")


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(MultilineRetry)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(0 if result.wasSuccessful() and result.testsRun == 5 and not result.skipped else 1)
