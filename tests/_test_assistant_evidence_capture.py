"""Full assistant speech remains durable evidence without becoming a user fact.

Only extraction and embedding model boundaries are substituted. Captures, source
ownership, growth watermarks, cache publication, rebuild and API recall are real.
All examples are synthetic and independent of benchmark questions or answers.
"""
from __future__ import annotations

import copy
import json
import os
import shutil
import sys
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(HERE), str(ROOT)]
import _env_guard  # noqa: F401,E402
from _sandbox import make_sandbox  # noqa: E402
from nevertwice import api, embed_index, episodic_store, memory_hook as m  # noqa: E402

DAY = "2026-10-07"
PROJECT = "assistant_evidence"
SENTENCES = (
    "The amberlens431 candidate keeps a separate manifest for each draft, so a reviewer "
    "can compare a proposed route with the currently selected route before making any "
    "changes to the workshop plan.",
    "The coppergate629 candidate records a checksum beside each transferred sample, "
    "allowing a later inspection to identify an incomplete copy without treating a "
    "successful directory listing as proof that every sample arrived.",
    "The silverloom257 candidate groups unfinished repairs by the bench that owns them, "
    "while retaining the original inspection notes and the date of each observation so "
    "another shift can distinguish an old concern from a new incident.",
    "The violettrail883 candidate is an unconfirmed possibility for the backup route, "
    "pending a separate discussion of delivery constraints and storage capacity; this "
    "description does not establish that the user selected or approved this candidate.",
    "The zircontail882 candidate labels the last crate as pending review and preserves "
    "its original receipt, including the stated measurement conditions and inspection "
    "date, so the final entry remains available when the earlier summary omits it.",
)
LATER = "A separate unconfirmed possibility is the cobaltwing564 route, subject to approval."
EXTRACTION = {
    "project_relevant": True,
    "session_summary": "A discussion of candidate workshop routes.",
    "patterns": [{"title": "Record unresolved choices",
                  "description": "Keep an undecided route distinct from a selected route."}],
    "mistakes": [], "decisions": [], "context_update": "",
}


class AssistantEvidenceCapture(unittest.TestCase):
    def setUp(self):
        self.vault = make_sandbox(m, offline=True)
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.dict(os.environ, {
            "NEVERTWICE_EXTRACT_MODE": "all", "NEVERTWICE_EPISODIC_INDEX": "1",
            "NEVERTWICE_TELEMETRY_READONLY": "1",
        }))
        self.extractor = self.stack.enter_context(patch.object(
            m, "generate_json", side_effect=lambda *a, **k: copy.deepcopy(EXTRACTION)))
        self.stack.enter_context(patch.object(m, "embed_text", return_value=[1.0, 0.0]))
        self.stack.enter_context(patch.object(m, "embed_cache_usable", return_value=True))

    def capture(self, sid="assistant-full", text=None, *, db=None, path="", project=PROJECT):
        return m.process_session(
            sid, str(ROOT), path, "ingest", {} if db is None else db,
            transcript_text=text, project_override=project, timestamp=DAY)

    @staticmethod
    def dialogue():
        return ("user: I have not selected a workshop route.\nassistant: "
                + " ".join(SENTENCES)
                + "\nuser: The choice remains undecided.\nassistant: " + LATER)

    def source_bytes(self):
        return {p.name: p.read_bytes() for p in (self.vault / "Episodes").glob("*.md")}

    def assert_preserved(self, records, sentences):
        joined = "\n".join(r["desc"] for r in records.values())
        for sentence in sentences:
            with self.subTest(sentence=sentence.split()[1]):
                self.assertIn(sentence, joined, "an original assistant sentence was lost")

    def test_long_and_later_replies_are_present_in_sources_and_index(self):
        # Catches a first-chunk or first-reply persistence quota. Each sentence is
        # below the chunk limit; the whole reply exceeds two ordinary chunks.
        self.assertTrue(self.capture(text=self.dialogue()))
        self.assertEqual(self.extractor.call_count, 1,
                         "full evidence must not require another extraction call")
        self.assert_preserved(episodic_store.load(self.vault), (*SENTENCES, LATER))
        self.assert_preserved(m.load_embed_cache(), (*SENTENCES, LATER))

    def test_stored_assistant_text_keeps_role_and_lower_confidence(self):
        # Catches relabelling retained assistant speech as a confirmed user fact.
        self.assertTrue(self.capture(text=self.dialogue()))
        sources = episodic_store.load(self.vault)
        user = [r for r in sources.values() if "Speaker: user" in r["desc"]]
        assistant = [r for r in sources.values() if "[Assistant context" in r["desc"]]
        self.assertTrue(user)
        self.assertTrue(assistant)
        cache = m.load_embed_cache()
        for stem, record in sources.items():
            if "[Assistant context" not in record["desc"]:
                continue
            with self.subTest(stem=stem):
                self.assertIn("NOT a confirmed user fact", record["desc"])
                self.assertNotIn("Speaker: user", record["desc"])
                self.assertLess(record["confidence"], min(r["confidence"] for r in user))
                self.assertEqual(cache[stem]["desc"], record["desc"])
                self.assertEqual(cache[stem]["confidence"], record["confidence"])

    def test_retry_reuses_original_sources_without_losing_late_speech(self):
        # Catches duplicated/replaced source identities on a retry without a watermark.
        text = self.dialogue()
        self.assertTrue(self.capture(text=text))
        before = self.source_bytes()
        self.assertTrue(self.capture(text=text))
        self.assertEqual(self.source_bytes(), before)
        self.assert_preserved(episodic_store.load(self.vault), (*SENTENCES, LATER))

    def test_file_growth_adds_all_assistant_tail_and_preserves_old_sources(self):
        # Catches tail truncation and ordinal reuse when a session grows after capture.
        path = self.vault / "transcripts" / "assistant-growth.jsonl"

        def append(role, text):
            content = [{"type": "text", "text": text}] if role == "assistant" else text
            event = {"type": role, "timestamp": f"{DAY}T12:00:00Z", "cwd": str(ROOT),
                     "message": {"role": role, "content": content}}
            with path.open("a", encoding="utf-8", newline="") as stream:
                stream.write(json.dumps(event) + "\n")

        append("user", "I have not selected a workshop route.")
        append("assistant", LATER)
        db = {}
        self.assertTrue(self.capture("assistant-grow", db=db, path=str(path)))
        before = self.source_bytes()
        append("user", "The choice still remains undecided.")
        append("assistant", " ".join(SENTENCES))
        self.assertTrue(self.capture("assistant-grow", db=db, path=str(path)))
        after = self.source_bytes()
        self.assertTrue(all(after.get(name) == raw for name, raw in before.items()),
                        "growth replaced earlier canonical evidence")
        self.assert_preserved(episodic_store.load(self.vault), (*SENTENCES, LATER))
        self.assertFalse(self.capture("assistant-grow", db=db, path=str(path)))
        self.assertEqual(self.source_bytes(), after)

    def test_identical_speech_in_different_owners_keeps_distinct_identities(self):
        # Catches dedup across sessions sharing the legacy suffix or across projects.
        text = "user: I have not selected a route.\nassistant: " + LATER
        for sid, project in (("first-abc123", PROJECT), ("second-abc123", PROJECT),
                             ("first-abc123", "different_project")):
            self.assertTrue(self.capture(sid, text, project=project))
        sources = episodic_store.load(self.vault)
        carriers = [(s, r) for s, r in sources.items() if LATER in r["desc"]]
        self.assertEqual(len(carriers), 3, "independently owned speech was overwritten")
        self.assertEqual(len({r["episode_source"] for _, r in carriers}), 3)
        self.assertEqual({r["project"] for _, r in carriers}, {PROJECT, "different_project"})
        self.assertEqual(len(self.source_bytes()), len(sources))

    def test_markdown_only_rebuild_restores_all_speech_and_epistemic_status(self):
        # Catches reliance on a discarded cache for late text, role or confidence.
        self.assertTrue(self.capture(text=self.dialogue()))
        original = episodic_store.load(self.vault)
        cold = make_sandbox(m, offline=True)
        for source in self.vault.rglob("*.md"):
            dest = cold / source.relative_to(self.vault)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, dest)
        with patch.object(m, "embed_text", return_value=[1.0, 0.0]):
            embed_index._run_embed(True)
        restored = m.load_embed_cache()
        for stem, source in original.items():
            with self.subTest(stem=stem):
                self.assertIn(stem, restored)
                for field in ("desc", "confidence", "project", "episode_source"):
                    self.assertEqual(restored[stem][field], source[field])
        self.assert_preserved(restored, (*SENTENCES, LATER))

    def test_assistant_only_reply_keeps_final_content_without_user_attribution(self):
        # Catches a quota hidden by the presence of a confirmed user episode.
        self.assertTrue(self.capture(text="assistant: " + " ".join(SENTENCES)))
        records = episodic_store.load(self.vault)
        self.assert_preserved(records, SENTENCES)
        for record in records.values():
            self.assertIn("[Assistant context", record["desc"])
            self.assertIn("NOT a confirmed user fact", record["desc"])
            self.assertNotIn("Speaker: user", record["desc"])
            self.assertLess(record["confidence"], 0.9)

    def test_public_recall_reaches_late_speech_after_real_capture(self):
        # Catches a source/index mismatch that makes preserved late content inaccessible.
        self.assertTrue(self.capture(text=self.dialogue()))
        hits = api.recall("What did the assistant say about zircontail882?", PROJECT,
                          k=10, rerank=False, xrerank=False)
        carriers = [r for r in hits if "zircontail882" in r["description"]]
        self.assertTrue(carriers, "late assistant evidence never reached API recall")
        for result in carriers:
            self.assertIn("[Assistant context", result["description"])
            self.assertIn("NOT a confirmed user fact", result["description"])
            self.assertNotIn("Speaker: user", result["description"])


if __name__ == "__main__":
    result = unittest.main(verbosity=2, exit=False).result
    raise SystemExit(0 if result.testsRun > 0 and result.wasSuccessful() else 1)
