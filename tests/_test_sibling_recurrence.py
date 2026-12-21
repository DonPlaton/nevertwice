"""Exact same-day sibling repeats reuse their source instead of churning archives."""
import unittest

import _env_guard  # noqa: F401 - isolate before engine imports
from _test_cross_session_note_preservation import (
    FIRST_DAY, PAYMENT, READS, PayloadFixture, m,
)


class SiblingRecurrence(PayloadFixture, unittest.TestCase):
    def repeat(self, anonymous):
        identities = {}
        for index in range(8):
            payload = (PAYMENT, READS)[index % 2]
            session = None if anonymous else f"{FIRST_DAY}-1200-nevertwice-session-{index:08d}"
            stem = self.write(payload, FIRST_DAY, session)
            if payload.query not in identities:
                identities[payload.query] = stem
            with self.subTest(index=index, invariant="stable source identity"):
                self.assertEqual(stem, identities[payload.query])
            self.assert_active_payload(payload, f"repeat-{index}")
        self.assertEqual(set(self.active()), set(identities.values()))
        cache, rows = self.records()
        self.assertEqual(set(cache), set(identities.values()))
        self.assertEqual(set(rows), set(identities.values()))
        self.assertEqual(len(list((self.vault / "Mistakes").rglob("*.md"))), 2)
        for stem in identities.values():
            fm = m._read_frontmatter_file(self.vault / "Mistakes" / f"{stem}.md")
            self.assertEqual(m._coerce_recurrence(fm.get("recurrence")), 4)
            if not anonymous:
                self.assertEqual(len(m._list_field(fm.get("sources"))), 4)

    def test_repeated_distinct_sessions_reuse_each_known_payload(self):
        self.repeat(False)

    def test_anonymous_repeats_reuse_each_known_payload(self):
        self.repeat(True)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(SiblingRecurrence)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(0 if result.wasSuccessful() and result.testsRun == 2 and not result.skipped else 1)
