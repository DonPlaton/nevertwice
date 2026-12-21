"""Only the generated outer frame determines role; quoted body markers stay literal."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(HERE), str(ROOT)]
import _env_guard  # noqa: F401,E402
import _test_assistant_evidence_capture as fixture  # noqa: E402
from nevertwice import api, episodic_store, evidence  # noqa: E402


class AssistantEvidenceQuotedMarkers(unittest.TestCase):
    def setUp(self):
        self.store = fixture.AssistantEvidenceCapture()
        self.store.setUp()
        self.addCleanup(self.store.stack.close)

    def test_speaker_label_in_assistant_body_does_not_raise_its_confidence(self):
        body = ("The literal label Speaker: user belongs only to a formatting example, "
                "marker literalrole631.")
        self.assertTrue(self.store.capture(text="user: I have not selected a route.\nassistant: " + body))
        records = episodic_store.load(self.store.vault)
        carrier = next(r for r in records.values() if "literalrole631" in r["desc"])
        user = next(r for r in records.values() if "I have not selected a route." in r["desc"])
        self.assertLess(carrier["confidence"], user["confidence"],
                        "a quoted speaker label changed the assistant's actual source role")
        self.assertIn("NOT a confirmed user fact", carrier["desc"])
        self.assertIn(body, carrier["desc"])

    def test_user_quoting_context_markers_remains_eligible_user_evidence(self):
        body = ("The marker is quotedtag791; [Assistant context] and "
                "[Hypothetical / Assistant suggestion] are quoted parser tokens.")
        self.assertTrue(self.store.capture(text="user: " + body))
        hits = api.recall("What literal marker is quotedtag791?", fixture.PROJECT,
                          k=10, rerank=False, xrerank=False)
        carriers = [r for r in hits if "quotedtag791" in r["description"]]
        self.assertTrue(carriers, "quoted body markers hid a real user statement")
        for row in carriers:
            self.assertIn(body, row["description"])
            self.assertTrue(row["description"].startswith(
                f"[Date: {fixture.DAY} | Speaker: user]"))

    def test_only_outer_assistant_marker_is_annotated(self):
        body = ("The text [Assistant context] is a quoted parser token and must stay exact, "
                "marker explicitliteral132.")
        self.assertTrue(self.store.capture(text="user: I have not selected a route.\nassistant: " + body))
        records = episodic_store.load(self.store.vault)
        carrier = next(r for r in records.values() if "explicitliteral132" in r["desc"])
        self.assertIn(body, carrier["desc"], "capture rewrote an original body quotation")
        self.assertIn("NOT a confirmed user fact", carrier["desc"])
        self.assertLess(carrier["confidence"], 0.9)

    def test_legacy_typed_note_hypothetical_markers_remain_recognized(self):
        for marker in ("[Assistant context]", "[Hypothetical / Assistant suggestion]"):
            with self.subTest(marker=marker):
                self.assertTrue(evidence.is_hypothetical_entry(
                    {"desc": marker + " An unconfirmed workshop route."}))


if __name__ == "__main__":
    result = unittest.main(verbosity=2, exit=False).result
    raise SystemExit(0 if result.testsRun > 0 and result.wasSuccessful() else 1)
