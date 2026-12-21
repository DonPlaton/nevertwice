"""Session retries reuse exact notes with generated links and retain manual additions."""

import unittest
from unittest.mock import patch

import _env_guard  # noqa: F401 - isolate before importing the engine
from _test_cross_session_note_preservation import (
    FIRST_DAY, PAYMENT, PROJECT, PROJECT_DIR, PayloadFixture, m,
)


SESSION = "q25-exact-retry-through-process-session"
GATEWAY_TITLE = "Gateway retry safeguards"
NOTIFIER_TITLE = "Notifier dispatch receipt"
NOTIFIER_DESCRIPTION = "Send the dispatch receipt after the update completes."
MANUAL_TEXT = "Manual note: log the circuit state before releasing the gate."


class MultiItemSessionRetry(PayloadFixture, unittest.TestCase):
    def extract(self, *_args, **_kwargs):
        return {
            "project": PROJECT,
            "project_relevant": True,
            "session_summary": "Reviewed gateway retries and notifier dispatch.",
            "mistakes": [
                {"title": GATEWAY_TITLE, "description": PAYMENT.description,
                 "prevention": PAYMENT.prevention},
                {"title": NOTIFIER_TITLE, "description": NOTIFIER_DESCRIPTION},
            ],
            "patterns": [],
            "decisions": [],
        }

    def ingest_without_watermark(self):
        # A retry after source publication but before checkpointing sees no watermark.
        with (patch.dict("os.environ", {"NEVERTWICE_EXTRACT_MODE": "code"}),
              patch.object(m, "generate_json", side_effect=self.extract) as extractor,
              patch.object(m, "git_autocommit", return_value=None)):
            self.assertTrue(m.acquire_lock(timeout_s=3))
            try:
                self.assertTrue(m.process_session(
                    SESSION, str(PROJECT_DIR), "", "ingest", {},
                    transcript_text="user: Review gateway retry handling and notifier dispatch receipts.",
                    project_override=PROJECT, timestamp=FIRST_DAY,
                ))
            finally:
                m.release_lock()
            extractor.assert_called_once()

    def initial_sources(self):
        self.ingest_without_watermark()
        active = self.active()
        self.assertEqual(len(active), 2)
        gateway = m.typed_stem(FIRST_DAY, PROJECT, "mistake", GATEWAY_TITLE)
        notifier = m.typed_stem(FIRST_DAY, PROJECT, "mistake", NOTIFIER_TITLE)
        self.assertIn(f"## Related notes\n- [[{notifier}]]", active[gateway])
        self.assertIn(f"## Related notes\n- [[{gateway}]]", active[notifier])
        return gateway, notifier

    def assert_published(self, stems):
        expectations = {
            GATEWAY_TITLE: (PAYMENT.description, PAYMENT.prevention),
            NOTIFIER_TITLE: (NOTIFIER_DESCRIPTION, ""),
        }
        for layer, records in zip(("cache", "SQLite"), self.records(), strict=True):
            with self.subTest(layer=layer):
                self.assertEqual(set(records), stems)
                for rec in records.values():
                    self.assertEqual((rec["desc"], rec.get("prevention", "")), expectations[rec["title"]])

    def test_exact_crash_retry_reuses_both_generated_sources(self):
        gateway, notifier = self.initial_sources()
        before = self.active()
        self.assert_published({gateway, notifier})
        self.ingest_without_watermark()
        with self.subTest(layer="source"):
            self.assertEqual(set(self.active()), {gateway, notifier})
            for stem in (gateway, notifier):
                fm, body = m._read_frontmatter(self.active()[stem])
                prior_fm, prior_body = m._read_frontmatter(before[stem])
                self.assertEqual(body, prior_body)
                self.assertEqual(fm.get("session"), prior_fm.get("session"))
                self.assertFalse(fm.get("contested"))
        self.assert_published({gateway, notifier})

    def test_manual_prose_after_generated_links_is_preserved(self):
        gateway, notifier = self.initial_sources()
        self.assert_published({gateway, notifier})
        source = self.vault / "Mistakes" / f"{gateway}.md"
        self.assertTrue(m.acquire_lock(timeout_s=3))
        try:
            manual = source.read_text(encoding="utf-8").rstrip() + "\n\n" + MANUAL_TEXT + "\n"
            m.write_atomic(source, manual)
        finally:
            m.release_lock()
        self.ingest_without_watermark()
        active = self.active()
        with self.subTest(layer="manual source"):
            self.assertEqual(m._read_frontmatter(active[gateway])[1], m._read_frontmatter(manual)[1])
        additional = {stem for stem, text in active.items()
                      if stem != gateway and PAYMENT.prevention in text and MANUAL_TEXT not in text}
        with self.subTest(layer="active identities"):
            self.assertEqual(len(additional), 1)
            self.assertEqual(set(active), {gateway, notifier, *additional})
        self.assert_published({gateway, notifier, *additional})


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(MultiItemSessionRetry)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(0 if result.wasSuccessful() and result.testsRun == 2 and not result.skipped else 1)
