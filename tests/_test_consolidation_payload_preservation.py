"""Maintenance protects distinct typed-note payloads from judging and similarity merges."""

from datetime import date, timedelta
import unittest
from unittest.mock import patch

import _env_guard  # noqa: F401 - isolate before importing fixtures or the engine

from _test_cross_session_note_preservation import (
    PAYMENT, READS, PROJECT, TITLE, Payload, PayloadFixture, m,
)
from nevertwice import consolidate_memory as cm


TODAY = date.today()
DAYS = tuple((TODAY - timedelta(days=i)).isoformat() for i in (4, 3, 2, 1))
OLD_QUEUE = Payload("Record the queueledger before restarting a worker.",
                    "Verify the checkpoint.", "queueledger", "queueledger")
PAYMENT_QUEUE = Payload("Payment gateways use paymentledger for write recovery.",
                        PAYMENT.prevention, PAYMENT.query, PAYMENT.hook_text)
READS_QUEUE = Payload("Read gateways use readledger for backoff accounting.",
                      READS.prevention, READS.query, READS.hook_text)


class ConsolidationPayloadPreservation(PayloadFixture, unittest.TestCase):
    def seed_older_writer_duplicate(self):
        """Load the shape of a preexisting duplicate without admission deduplicating it."""
        title = "Worker checkpoint queue"
        first_session = f"{DAYS[2]}-1000-nevertwice-session-33333333"
        second_session = f"{DAYS[3]}-1000-nevertwice-session-44444444"
        old = self.write(OLD_QUEUE, DAYS[2], first_session, title=title)
        newer = m.typed_stem(DAYS[3], PROJECT, "mistake", title)
        text = self.active()[old].replace(first_session, second_session).replace(DAYS[2], DAYS[3])
        self.assertTrue(m.acquire_lock(timeout_s=3))
        try:
            m.write_atomic(self.vault / "Mistakes" / f"{newer}.md", text)
            self.assertTrue(m.update_embeddings([
                (newer, "mistake", PROJECT, title, OLD_QUEUE.description, OLD_QUEUE.prevention)
            ]))
            self.assertTrue(m._mark_contested(self.vault / "Mistakes" / f"{old}.md", newer))
        finally:
            m.release_lock()
        return old, newer

    def test_two_adjudication_passes_skip_distinct_pair_and_handle_later_exact_pair(self):
        first = self.write(PAYMENT_QUEUE, DAYS[0], f"{DAYS[0]}-1000-nevertwice-session-11111111")
        second = self.write(READS_QUEUE, DAYS[1], f"{DAYS[1]}-1000-nevertwice-session-22222222")
        duplicates = self.seed_older_writer_duplicate()
        self.assertEqual(set(self.active()), {first, second, *duplicates})
        self.assert_active_payload(PAYMENT_QUEUE, "before")
        self.assert_active_payload(READS_QUEUE, "before")
        calls = []

        def verdict(*args, **kwargs):
            calls.append((args, kwargs))
            return True

        for pass_number in (1, 2):
            calls.clear()
            self.assertTrue(m.acquire_lock(timeout_s=3))
            try:
                cm.adjudicate_contested(apply=True, has_llm=True, cap=1, judge=verdict)
            finally:
                m.release_lock()
            with self.subTest(pass_number=pass_number, check="judge received no protected pair"):
                self.assertFalse(any(TITLE in str(call) for call in calls), calls)
            with self.subTest(pass_number=pass_number, check="later exact duplicate processed"):
                self.assertEqual(len(set(duplicates) & set(self.active())), 1)
            with self.subTest(pass_number=pass_number, check="protected source identities"):
                self.assertLessEqual({first, second}, set(self.active()))
            self.assert_active_payload(PAYMENT_QUEUE, f"pass-{pass_number}")
            self.assert_active_payload(READS_QUEUE, f"pass-{pass_number}")

    def test_two_maintenance_passes_keep_high_similarity_distinct_legacy_notes(self):
        self.embed.return_value = [1.0, 0.0]
        first = self.write(PAYMENT, DAYS[0], None, title="Gateway retry safeguards primary")
        second = self.write(READS, DAYS[1], None, title="Gateway retry safeguards secondary")
        self.assertNotEqual(first, second)
        self.assertEqual(set(self.active()), {first, second})
        cache, _ = self.records()
        self.assertEqual(cache[first]["vec"], cache[second]["vec"])
        self.assert_active_payload(PAYMENT, "before")
        self.assert_active_payload(READS, "before")
        with (
            patch.object(m, "llm_available", return_value=False),
            patch.object(m, "git_autocommit"),
            patch.object(cm, "find_clusters", wraps=cm.find_clusters) as clustering,
        ):
            for pass_number in (1, 2):
                sys_calls_before = clustering.call_count
                # Run the same entry point as the scheduled maintenance job.
                with patch.object(cm.sys, "argv", ["nevertwice-consolidate", "--apply"]):
                    cm.main()
                self.assertGreater(clustering.call_count, sys_calls_before)
                with self.subTest(pass_number=pass_number, check="both sources remain active"):
                    self.assertEqual(set(self.active()), {first, second})
                self.assert_active_payload(PAYMENT, f"maintenance-{pass_number}")
                self.assert_active_payload(READS, f"maintenance-{pass_number}")


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(ConsolidationPayloadPreservation)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(0 if result.wasSuccessful() and result.testsRun == 2 and not result.skipped else 1)
