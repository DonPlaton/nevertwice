"""A judge respects withdrawn authority, and retries retain manual wikilinks."""

import unittest

import _env_guard  # noqa: F401 - isolate before importing the engine
import _test_deferred_claim_integrity as claim_fixture
import _test_multi_item_session_retry as session_fixture
from _test_cross_session_note_preservation import PayloadFixture, m


class ClaimRevocation(PayloadFixture, unittest.TestCase):
    source = claim_fixture.DeferredClaimIntegrity.source
    write_claim = claim_fixture.DeferredClaimIntegrity.write_claim
    establish_claim = claim_fixture.DeferredClaimIntegrity.establish_claim
    adjudicate = claim_fixture.DeferredClaimIntegrity.adjudicate
    assert_active_identities = claim_fixture.DeferredClaimIntegrity.assert_active_identities

    def test_claim_withdrawn_during_judge_cannot_retire_target(self):
        old, new = self.establish_claim()

        def withdraw_claim():
            source = self.source(new)
            text = source.read_text(encoding="utf-8")
            m.write_atomic(source, m._stamp_frontmatter(text, {"replacement_candidates": []}))

        calls = self.adjudicate(withdraw_claim)
        self.assertEqual([call[0] for call in calls], [claim_fixture.OLD_TITLE])
        self.assert_active_identities(old, new)
        self.assertNotIn(old, m._read_frontmatter_file(self.source(new)).get("supersedes") or [])


class ManualRelatedLinks(PayloadFixture, unittest.TestCase):
    extract = session_fixture.MultiItemSessionRetry.extract
    ingest_without_watermark = session_fixture.MultiItemSessionRetry.ingest_without_watermark
    initial_sources = session_fixture.MultiItemSessionRetry.initial_sources

    def verify_manual_link_preserved(self, link):
        gateway, notifier = self.initial_sources()
        source = self.vault / "Mistakes" / f"{gateway}.md"
        before = source.read_text(encoding="utf-8")
        generated = f"- [[{notifier}]]"
        manual = before.replace(generated, generated + f"\n- [[{link.format(notifier=notifier)}]]", 1)
        self.assertNotEqual(manual, before)
        self.assertTrue(m.acquire_lock(timeout_s=3))
        try:
            m.write_atomic(source, manual)
        finally:
            m.release_lock()

        self.ingest_without_watermark()
        active = self.active()
        with self.subTest(invariant="manual link is source text"):
            self.assertEqual(m._read_frontmatter(active[gateway])[1], m._read_frontmatter(manual)[1])
        with self.subTest(invariant="ambiguous source gets a sibling"):
            self.assertEqual(len(active), 3)
            self.assertTrue({gateway, notifier}.issubset(active))

    def test_related_footer_with_manual_alias_is_preserved(self):
        self.verify_manual_link_preserved("{notifier}|Dispatch")

    def test_related_footer_with_manual_anchor_is_preserved(self):
        self.verify_manual_link_preserved("{notifier}#Escalation")

    def test_related_footer_with_manual_subpath_is_preserved(self):
        self.verify_manual_link_preserved("Manual/{notifier}")


if __name__ == "__main__":
    loader = unittest.defaultTestLoader
    suite = unittest.TestSuite(loader.loadTestsFromTestCase(cls) for cls in (ClaimRevocation, ManualRelatedLinks))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(0 if result.wasSuccessful() and result.testsRun == 4 and not result.skipped else 1)
