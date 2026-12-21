"""Deferred destructive claims follow substantive assertions and survive safe retry boundaries."""

import unittest
from unittest.mock import patch

import _env_guard  # noqa: F401 - isolate before importing the engine
from _test_cross_session_note_preservation import (
    FIRST, FIRST_DAY, PAYMENT, READS, SECOND, SECOND_DAY, Payload, PayloadFixture, m,
)
from nevertwice import consolidate_memory as cm


OLD_TITLE = "Prior gateway recovery procedure"
NEW_TITLE = "Approved gateway recovery procedure"
OTHER_TITLE = "Legacy queue recovery procedure"
UNRELATED = Payload("Document the copperledger for a schema migration.",
                    "Verify the rollback inventory before cutover.", "copperledger", "copperledger")
MANUAL_CONTINUATION = "Manual continuation: route overnight requests to the inspection queue."


class DeferredClaimIntegrity(PayloadFixture, unittest.TestCase):
    def source(self, stem):
        return self.vault / "Mistakes" / f"{stem}.md"

    def write_claim(self, target):
        with patch.object(m, "EXPLICIT_RETIRE", "judge"):
            return self.write(READS, SECOND_DAY, SECOND, title=NEW_TITLE, supersedes=target)

    def establish_claim(self):
        old = self.write(PAYMENT, FIRST_DAY, FIRST, title=OLD_TITLE)
        new = self.write_claim(OLD_TITLE)
        self.assertEqual(set(self.active()), {old, new})
        return old, new

    def edit_continuation(self, stem, description):
        source = self.source(stem)
        text = source.read_text(encoding="utf-8")
        self.assertIn(description + "\n", text)
        revised = text.replace(description + "\n", description + "\n" + MANUAL_CONTINUATION + "\n", 1)
        m.write_atomic(source, revised)

    def adjudicate(self, before_reply=None):
        calls = []

        def judge(old_title, old_desc, new_desc, project):
            calls.append((old_title, old_desc, new_desc, project))
            if before_reply is not None:
                before_reply()
            return True

        self.assertTrue(m.acquire_lock(timeout_s=3))
        try:
            with patch.object(m, "EXPLICIT_RETIRE", "judge"):
                cm.adjudicate_contested(apply=True, has_llm=True, judge=judge)
        finally:
            m.release_lock()
        return calls

    def assert_active_identities(self, *expected):
        with self.subTest(layer="source"):
            self.assertEqual(set(self.active()), set(expected))
        for layer, records in zip(("cache", "SQLite"), self.records(), strict=True):
            with self.subTest(layer=layer):
                self.assertEqual(set(records), set(expected))

    def test_pending_claim_cannot_replace_an_updated_target_stem(self):
        old, new = self.establish_claim()
        refreshed = self.write(UNRELATED, FIRST_DAY, FIRST, title=OLD_TITLE, supersedes=OLD_TITLE)
        self.assertEqual(refreshed, old)
        self.assertIn(UNRELATED.description, self.active()[old])
        calls = self.adjudicate()
        with self.subTest(stage="stale claim never submitted"):
            self.assertEqual(calls, [])
        self.assert_active_identities(old, new)
        with self.subTest(stage="updated assertion preserved"):
            self.assertIn(UNRELATED.description, self.active().get(old, ""))

    def test_manual_claimant_edit_invalidates_claim_even_when_first_line_matches(self):
        old, new = self.establish_claim()
        self.edit_continuation(new, READS.description)
        calls = self.adjudicate()
        with self.subTest(stage="stale claim never submitted"):
            self.assertEqual(calls, [])
        self.assert_active_identities(old, new)
        self.assertIn(MANUAL_CONTINUATION, self.active()[new])

    def test_edit_during_judge_cannot_retire_changed_target(self):
        old, new = self.establish_claim()
        calls = self.adjudicate(lambda: self.edit_continuation(old, PAYMENT.description))
        self.assertEqual([call[0] for call in calls], [OLD_TITLE])
        self.assert_active_identities(old, new)
        with self.subTest(stage="updated assertion preserved"):
            self.assertIn(MANUAL_CONTINUATION, self.active().get(old, ""))

    def test_recurrence_edit_during_judge_keeps_substantive_authority(self):
        old, new = self.establish_claim()

        def update_recurrence():
            source = self.source(new)
            text = source.read_text(encoding="utf-8")
            m.write_atomic(source, m._stamp_frontmatter(text, {"recurrence": 4}))

        calls = self.adjudicate(update_recurrence)
        self.assertEqual([call[0] for call in calls], [OLD_TITLE])
        self.assert_active_identities(new)
        fm = m._read_frontmatter_file(self.source(new))
        self.assertGreaterEqual(m._coerce_recurrence(fm.get("recurrence")), 4)

    def test_exact_refresh_keeps_prior_explicit_target_and_adds_new_target(self):
        old, new = self.establish_claim()
        other = self.write(UNRELATED, FIRST_DAY, FIRST, title=OTHER_TITLE)
        self.assertEqual(self.write_claim(OTHER_TITLE), new)
        calls = self.adjudicate()
        with self.subTest(stage="both exact targets judged once"):
            self.assertCountEqual([call[0] for call in calls], [OLD_TITLE, OTHER_TITLE])
        self.assert_active_identities(new)
        for stem in (old, other):
            with self.subTest(retired=stem):
                self.assertTrue((self.source(stem).parent / "Superseded" / f"{stem}.md").is_file())

    def test_durable_claim_recovers_after_failed_reverse_stamp(self):
        old = self.write(PAYMENT, FIRST_DAY, FIRST, title=OLD_TITLE)
        before = self.source(old).read_bytes()
        write_atomic = m.write_atomic
        blocked = []

        def fail_predecessor_write(path, *args, **kwargs):
            if path == self.source(old):
                blocked.append(path)
                raise PermissionError("injected reverse-stamp failure")
            return write_atomic(path, *args, **kwargs)

        with patch.object(m, "write_atomic", side_effect=fail_predecessor_write):
            new = self.write_claim(OLD_TITLE)
        self.assertTrue(blocked, "The fault must reach the reverse stamp")
        self.assertEqual(self.source(old).read_bytes(), before)
        self.assert_active_identities(old, new)
        self.assertEqual(self.write(READS, SECOND_DAY, SECOND, title=NEW_TITLE), new)
        calls = self.adjudicate()
        with self.subTest(stage="persisted authority found by maintenance"):
            self.assertEqual([call[0] for call in calls], [OLD_TITLE])
        self.assert_active_identities(new)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(DeferredClaimIntegrity)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(0 if result.wasSuccessful() and result.testsRun == 6 and not result.skipped else 1)
