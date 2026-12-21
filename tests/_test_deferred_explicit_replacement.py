"""Explicit claims retain exact target authority when policy defers retirement to the judge."""

import unittest
from unittest.mock import patch

import _env_guard  # noqa: F401 - isolate before importing fixtures or the engine
from _test_cross_session_note_preservation import (
    FIRST, FIRST_DAY, PAYMENT, READS, SECOND, SECOND_DAY, Payload, PayloadFixture, m,
)
from nevertwice import consolidate_memory as cm


OLD_TITLE = "Prior gateway recovery procedure"
NEW_TITLE = "Approved gateway recovery procedure"
OLD_LITERAL = Payload("The alphalimit is 30 seconds.  [facts] 30 seconds", "",
                      "alphalimit", "The alphalimit is 30 seconds.")
NEW_LITERAL = Payload("The betalimit is 5 seconds.  [facts] 5 seconds", "",
                      "betalimit", "The betalimit is 5 seconds.")
UNVERIFIED_LITERAL = Payload("The betalimit is 5 seconds.  [facts] 50 seconds", "",
                             "betalimit", "The betalimit is 5 seconds.")


class DeferredExplicitReplacement(PayloadFixture, unittest.TestCase):
    def metadata(self, stem):
        return m._read_frontmatter_file(self.vault / "Mistakes" / f"{stem}.md")

    def pair(self, old, new, claim="supersedes", existing=()):
        first = self.write(old, FIRST_DAY, FIRST, title=OLD_TITLE)
        with patch.object(m, "EXPLICIT_RETIRE", "judge"):
            second = self.write(new, SECOND_DAY, SECOND, title=NEW_TITLE, **{claim: OLD_TITLE})
        with self.subTest(stage="pending authority", claim=claim):
            fields = self.metadata(second)
            self.assertEqual(fields.get("replacement_candidates"), [first])
        self.assertFalse(self.metadata(second).get("supersedes"))
        self.assertEqual(set(self.active()), {first, second, *existing})
        self.assert_active_payload(old, "before")
        self.assert_active_payload(new, "before")
        return first, second

    def adjudicate(self, response):
        calls = []

        def judge(old_title, old_desc, new_desc, project):
            calls.append((old_title, old_desc, new_desc, project))
            return response

        self.assertTrue(m.acquire_lock(timeout_s=3))
        try:
            with patch.object(m, "EXPLICIT_RETIRE", "judge"):
                stats = cm.adjudicate_contested(apply=True, has_llm=True, judge=judge)
        finally:
            m.release_lock()
        return stats, calls

    def assert_retired(self, first, second, successor, extra=()):
        self.assertEqual(set(self.active()), {second, *extra})
        archived = self.vault / "Mistakes" / "Superseded" / f"{first}.md"
        self.assertTrue(archived.is_file())
        self.assertIn("superseded_via: judge", archived.read_text(encoding="utf-8"))
        self.assertIn(first, self.metadata(second).get("supersedes") or [])
        cache, indexed = self.records()
        self.assertNotIn(first, cache)
        self.assertNotIn(first, indexed)
        self.assert_active_payload(successor, "after")

    def test_deferred_supersedes_retires_only_when_judge_confirms(self):
        first, second = self.pair(PAYMENT, READS)
        stats, calls = self.adjudicate(True)
        with self.subTest(stage="judge consulted"):
            self.assertEqual([call[0] for call in calls], [OLD_TITLE])
        with self.subTest(stage="retirement counted"):
            self.assertEqual(stats["replaces"], 1)
        self.assert_retired(first, second, READS)

    def test_deferred_verified_literal_retires_after_confirmation(self):
        first, second = self.pair(OLD_LITERAL, NEW_LITERAL)
        stats, calls = self.adjudicate(True)
        with self.subTest(stage="verified literal admitted"):
            self.assertEqual([call[0] for call in calls], [OLD_TITLE])
            self.assertEqual(stats["vetoed"], 0)
        self.assert_retired(first, second, NEW_LITERAL)

    def test_deferred_contradicts_negative_verdict_keeps_both_live(self):
        first, second = self.pair(PAYMENT, READS, claim="contradicts")
        stats, calls = self.adjudicate(False)
        with self.subTest(stage="separate verdict"):
            self.assertEqual([call[0] for call in calls], [OLD_TITLE])
            self.assertEqual(stats["separate"], 1)
        self.assertEqual(set(self.active()), {first, second})
        self.assertFalse(self.metadata(second).get("supersedes"))
        self.assert_active_payload(PAYMENT, "after")
        self.assert_active_payload(READS, "after")

    def test_explicit_authority_does_not_override_unverified_value_veto(self):
        first, second = self.pair(OLD_LITERAL, UNVERIFIED_LITERAL)
        stats, calls = self.adjudicate(True)
        with self.subTest(stage="unverified value guard"):
            self.assertEqual([call[0] for call in calls], [OLD_TITLE])
            self.assertEqual(stats["vetoed"], 1)
        self.assertEqual(set(self.active()), {first, second})
        self.assertFalse(self.metadata(second).get("supersedes"))
        self.assert_active_payload(OLD_LITERAL, "after")
        self.assert_active_payload(UNVERIFIED_LITERAL, "after")

    def test_candidate_authorizes_only_the_named_old_stem(self):
        unrelated = Payload("Keep the gammaqueue available during cutover.", "", "gammaqueue", "gammaqueue")
        other = self.write(unrelated, FIRST_DAY, None, title="Unrelated queue continuity")
        first, second = self.pair(PAYMENT, READS, existing=(other,))
        self.assertTrue(m.acquire_lock(timeout_s=3))
        try:
            self.assertTrue(m._mark_contested(self.vault / "Mistakes" / f"{other}.md", second))
        finally:
            m.release_lock()
        self.assert_active_payload(unrelated, "before")
        stats, calls = self.adjudicate(True)
        with self.subTest(stage="only named candidate submitted"):
            self.assertEqual([call[0] for call in calls], [OLD_TITLE])
            self.assertEqual(stats["replaces"], 1)
        self.assert_retired(first, second, READS, extra=(other,))
        self.assert_active_payload(unrelated, "after")

    def test_separate_verdict_consumes_authority_even_if_reverse_link_reappears(self):
        first, second = self.pair(PAYMENT, READS)
        stats, calls = self.adjudicate(False)
        with self.subTest(stage="separate consumed"):
            self.assertEqual([call[0] for call in calls], [OLD_TITLE])
            self.assertEqual(stats["separate"], 1)
            self.assertNotIn(first, self.metadata(second).get("replacement_candidates") or [])
        self.assertTrue(m.acquire_lock(timeout_s=3))
        try:
            self.assertTrue(m._mark_contested(self.vault / "Mistakes" / f"{first}.md", second))
        finally:
            m.release_lock()
        _, calls = self.adjudicate(True)
        self.assertEqual(calls, [])
        self.assertEqual(set(self.active()), {first, second})
        self.assertFalse(self.metadata(second).get("supersedes"))
        self.assert_active_payload(PAYMENT, "after")
        self.assert_active_payload(READS, "after")

    def test_changed_rewrite_does_not_inherit_previous_authority(self):
        first, second = self.pair(PAYMENT, READS)
        changed = Payload("Record the rollbackledger before deploying at night.", "Use the audited rollback window.",
                          "rollbackledger", "rollbackledger")
        self.assertEqual(self.write(changed, SECOND_DAY, SECOND, title=NEW_TITLE,
                                    supersedes=NEW_TITLE), second)
        self.assertNotIn(first, self.metadata(second).get("replacement_candidates") or [])
        _, calls = self.adjudicate(True)
        self.assertEqual(calls, [])
        self.assertEqual(set(self.active()), {first, second})
        self.assert_active_payload(PAYMENT, "after")
        self.assert_active_payload(changed, "after", allow_prior=True)

    def test_exact_retry_of_claiming_note_keeps_its_authority(self):
        first, second = self.pair(PAYMENT, READS)
        self.assertEqual(self.write(READS, SECOND_DAY, SECOND, title=NEW_TITLE), second)
        with self.subTest(stage="authority retained over retry"):
            self.assertEqual(self.metadata(second).get("replacement_candidates"), [first])
        self.assertFalse(self.metadata(second).get("supersedes"))
        stats, calls = self.adjudicate(True)
        with self.subTest(stage="judged once"):
            self.assertEqual([call[0] for call in calls], [OLD_TITLE])
            self.assertEqual(stats["replaces"], 1)
        self.assert_retired(first, second, READS)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(DeferredExplicitReplacement)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(0 if result.wasSuccessful() and result.testsRun == 8 and not result.skipped else 1)
