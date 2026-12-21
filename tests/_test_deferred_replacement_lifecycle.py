"""A completed judgement cannot authorize a recreated stem, and interruption keeps its sources."""

import unittest
from unittest.mock import patch

import _env_guard  # noqa: F401 - isolate before importing fixtures or the engine
import _test_deferred_explicit_replacement as deferred
from _test_cross_session_note_preservation import FIRST_DAY, PAYMENT, PROJECT, READS, Payload, m


class DeferredReplacementLifecycle(deferred.DeferredExplicitReplacement):
    def assert_both_live(self, old, successor):
        self.assertEqual(set(self.active()), {old, successor})
        self.assertFalse((self.vault / "Mistakes" / "Superseded" / f"{old}.md").exists())

    def test_successful_retirement_consumes_authority(self):
        old, successor = self.pair(PAYMENT, READS)
        self.adjudicate(True)
        self.assert_retired(old, successor, READS)
        self.assertNotIn(old, self.metadata(successor).get("replacement_candidates") or [])

    def test_manually_restored_old_stem_cannot_reuse_completed_authority(self):
        old, successor = self.pair(PAYMENT, READS)
        source = self.active()[old]
        self.adjudicate(True)
        self.assert_retired(old, successor, READS)
        replacement = Payload("Record the capacityledger before rotating a standby.", PAYMENT.prevention,
                              "capacityledger", "capacityledger")
        # A regular writer reserves Superseded stems. Model a manual restoration
        # of that filename with different contents and a stale reverse link.
        restored = self.vault / "Mistakes" / f"{old}.md"
        self.assertFalse(restored.exists())
        self.assertTrue(m.acquire_lock(timeout_s=3))
        try:
            self.assertIn(PAYMENT.description, source)
            m.write_atomic(restored, source.replace(PAYMENT.description, replacement.description, 1))
            self.assertTrue(m.update_embeddings([
                (old, "mistake", PROJECT, deferred.OLD_TITLE, replacement.description, replacement.prevention)
            ]))
            self.assertTrue(m._mark_contested(restored, successor))
        finally:
            m.release_lock()
        self.assert_active_payload(replacement, "restored")
        restored_source = restored.read_bytes()
        _, calls = self.adjudicate(True)
        self.assertEqual(calls, [])
        self.assertEqual(set(self.active()), {old, successor})
        self.assertEqual(restored.read_bytes(), restored_source)
        self.assert_active_payload(replacement, "after-stale-link")
        self.assert_active_payload(READS, "after-stale-link")

    def test_failed_retirement_restores_the_original_candidate(self):
        old, successor = self.pair(PAYMENT, READS)
        before = (self.vault / "Mistakes" / f"{successor}.md").read_bytes()
        with patch.object(m, "supersede_note", return_value=False) as refused:
            stats, calls = self.adjudicate(True)
        refused.assert_called_once()
        self.assertEqual(len(calls), 1)
        self.assertEqual(stats["errors"], 1)
        self.assert_both_live(old, successor)
        self.assertEqual((self.vault / "Mistakes" / f"{successor}.md").read_bytes(), before)
        self.assertEqual(self.metadata(successor).get("replacement_candidates"), [old])
        _, calls = self.adjudicate(True)
        self.assertEqual(len(calls), 1)
        self.assert_retired(old, successor, READS)

    def test_stop_after_durable_carry_keeps_sources_and_consumes_authority(self):
        old, successor = self.pair(PAYMENT, READS)
        real_carry = deferred.cm._carry_into

        def stop_after_carry(*args, **kwargs):
            real_carry(*args, **kwargs)
            raise KeyboardInterrupt("stop after the real carry write, before retirement")

        with (
            patch.object(deferred.cm, "_carry_into", side_effect=stop_after_carry) as interrupted,
            self.assertRaises(KeyboardInterrupt),
        ):
            self.adjudicate(True)
        interrupted.assert_called_once()
        self.assert_both_live(old, successor)
        with self.subTest(stage="consumed authority"):
            self.assertNotIn(old, self.metadata(successor).get("replacement_candidates") or [])
        self.assert_active_payload(PAYMENT, "interrupted")
        self.assert_active_payload(READS, "interrupted")
        _, calls = self.adjudicate(True)
        self.assertEqual(calls, [])
        self.assert_both_live(old, successor)

    def test_later_exact_repeat_does_not_strand_unresolved_authority(self):
        old, successor = self.pair(PAYMENT, READS)
        repeat = self.write(READS, "2026-11-16", "2026-11-16-1200-nevertwice-session-33333333",
                            title=deferred.NEW_TITLE)
        with self.subTest(stage="predecessor claim remains available"):
            self.assertIn(successor, self.active())
            self.assertEqual(self.metadata(successor).get("replacement_candidates"), [old])
        stats, calls = self.adjudicate(True)
        self.assertEqual([call[0] for call in calls].count(deferred.OLD_TITLE), 1)
        self.assertGreaterEqual(stats["replaces"], 1)
        self.assertNotIn(old, self.active())
        self.assertTrue((self.vault / "Mistakes" / "Superseded" / f"{old}.md").exists())
        self.assertTrue({repeat, successor} & set(self.active()))
        self.assert_active_payload(READS, "after", allow_earlier=True)


if __name__ == "__main__":
    names = [name for name in vars(DeferredReplacementLifecycle) if name.startswith("test_")]
    assert len(names) == 5
    result = unittest.TextTestRunner(verbosity=2).run(
        unittest.TestSuite(DeferredReplacementLifecycle(name) for name in names)
    )
    raise SystemExit(0 if result.wasSuccessful() and result.testsRun == len(names) and not result.skipped else 1)
