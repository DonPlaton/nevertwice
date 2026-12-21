"""Role eligibility is shared by every offline recall route and query language.

Sources and derived indexes are real. Only the unavailable embedding boundary is
substituted; no ranking, role predicate, API response or expected result is mocked.
"""
from __future__ import annotations

import os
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
from nevertwice import api, episodic_store, memory_hook as m  # noqa: E402

DAY = "2026-10-08"
PROJECT = "role_evidence"
USER = (f"[Date: {DAY} | Speaker: user] The quartzrelay748 setup remains undecided; "
        "I have not selected a backup route.")
ASSISTANT = (
    f"[Date: {DAY}] [Assistant context — hypothetical/suggestion ONLY, NOT a confirmed "
    "user fact; use ONLY if asked about assistant suggestions/hypotheticals, "
    "otherwise treat as unprovided/unanswerable] "
    "An unconfirmed possibility for quartzrelay748 is the moonlitbridge946 route.")
ROUTES = ("embedded", "text_only", "mixed_user_vector", "mixed_assistant_vector")


class AssistantEvidenceRetrieval(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.dict(os.environ, {
            "NEVERTWICE_TELEMETRY_READONLY": "1",
        }))

    def install(self, route, *, assistant_only=False):
        self.vault = make_sandbox(m, offline=True)
        records = []
        if not assistant_only:
            records.append((f"episode-{DAY}-role-0", "pattern", PROJECT,
                            "User workshop choice", USER, "", 0.9))
        records.append((f"episode-{DAY}-role-1", "pattern", PROJECT,
                        "Assistant workshop possibility", ASSISTANT, "", 0.55))
        records = episodic_store.persist(self.vault, "role-session", PROJECT, records, {})

        def vector(text, **kwargs):
            is_assistant = "[Assistant context" in text
            enabled = (route == "embedded"
                       or route == "mixed_user_vector" and not is_assistant
                       or route == "mixed_assistant_vector" and is_assistant)
            return [1.0, 0.0] if enabled else None

        with patch.object(m, "embed_text", side_effect=vector), \
                patch.object(m, "embed_cache_usable", return_value=True):
            m.update_embeddings(records)

    @staticmethod
    def recall(query):
        return api.recall(query, PROJECT, k=10, rerank=False, xrerank=False)

    def assert_explicit_speech_reachable(self, query):
        for route in ROUTES:
            with self.subTest(route=route, query=query):
                self.install(route)
                hits = self.recall(query)
                carriers = [r for r in hits if "moonlitbridge946" in r["description"]]
                self.assertTrue(carriers, "explicit recall of assistant speech was filtered out")
                for row in carriers:
                    self.assertEqual(row["description"], ASSISTANT)
                    self.assertTrue(row["low_confidence"])
                    self.assertNotIn("Speaker: user", row["description"])

    def test_english_named_assistant_reference_reaches_its_evidence(self):
        self.assert_explicit_speech_reachable("What did the assistant say about quartzrelay748?")

    def test_english_second_person_reference_reaches_its_evidence(self):
        self.assert_explicit_speech_reachable("What did you mention about quartzrelay748?")

    def test_russian_named_assistant_reference_reaches_its_evidence(self):
        self.assert_explicit_speech_reachable("Что ассистент говорил про quartzrelay748?")

    def test_russian_second_person_reference_reaches_its_evidence(self):
        self.assert_explicit_speech_reachable("Что ты упоминал про quartzrelay748?")

    def test_user_fact_question_excludes_unconfirmed_guesses_in_every_route(self):
        # Catches eligibility applied only to vector candidates, bypassed by FTS
        # or text-only supplements, or ignoring a confirmed text-only user note.
        for route in ROUTES:
            with self.subTest(route=route):
                self.install(route)
                hits = self.recall("What backup route have I selected for quartzrelay748?")
                self.assertTrue(any(r["description"] == USER for r in hits))
                self.assertFalse(any("moonlitbridge946" in r["description"] for r in hits),
                                 "assistant possibility leaked into a user-fact evidence pool")

    def test_option_word_in_a_factual_question_does_not_authorize_a_guess(self):
        # 'option' is not evidence that a question asks what the assistant said.
        for route in ROUTES:
            for query in ("Which option did I choose for quartzrelay748?",
                          "Какой вариант я выбрал для quartzrelay748?"):
                with self.subTest(route=route, query=query):
                    self.install(route)
                    hits = self.recall(query)
                    self.assertTrue(any(r["description"] == USER for r in hits))
                    self.assertFalse(any("moonlitbridge946" in r["description"] for r in hits),
                                     "a generic choice word made an assistant guess a user fact")

    def test_advice_seeking_query_cannot_promote_a_guess_to_confirmed_evidence(self):
        # Preserve the existing advice fallback: ambiguous advice requests may
        # expose context, but any such context keeps its original epistemic tag.
        for route in ROUTES:
            for query in ("Should I use quartzrelay748 for the backup route?",
                          "Что мне стоит использовать для quartzrelay748?"):
                with self.subTest(route=route, query=query):
                    self.install(route)
                    hits = self.recall(query)
                    self.assertTrue(hits)
                    for row in hits:
                        if "moonlitbridge946" in row["description"]:
                            self.assertEqual(row["description"], ASSISTANT)
                            self.assertIn("NOT a confirmed user fact", row["description"])
                            self.assertNotIn("Speaker: user", row["description"])
                            self.assertTrue(row["low_confidence"])
                    source = episodic_store.load(self.vault)[f"episode-{DAY}-role-1"]
                    self.assertLess(source["confidence"], 0.9)

    def test_assistant_only_store_keeps_attributed_low_confidence_fallback(self):
        # Suppressing every assistant-only store would remove its sole evidence.
        for route in ("embedded", "text_only"):
            with self.subTest(route=route):
                self.install(route, assistant_only=True)
                hits = self.recall("What backup route is recorded for quartzrelay748?")
                self.assertTrue(hits)
                self.assertTrue(all(r["description"] == ASSISTANT for r in hits))
                self.assertTrue(all(r["low_confidence"] for r in hits))

    def test_recall_preserves_canonical_role_and_confidence(self):
        # A derived retrieval view must never rewrite attribution or certify a guess.
        for route in ROUTES:
            with self.subTest(route=route):
                self.install(route)
                before = {p.name: p.read_bytes()
                          for p in (self.vault / "Episodes").glob("*.md")}
                source = episodic_store.load(self.vault)
                hits = self.recall("What did the assistant say about quartzrelay748?")
                self.assertTrue(hits)
                for row in hits:
                    self.assertEqual(row["description"], source[row["stem"]]["desc"])
                self.assertEqual(before, {p.name: p.read_bytes()
                                         for p in (self.vault / "Episodes").glob("*.md")})
                self.assertLess(source[f"episode-{DAY}-role-1"]["confidence"],
                                source[f"episode-{DAY}-role-0"]["confidence"])


if __name__ == "__main__":
    result = unittest.main(verbosity=2, exit=False).result
    raise SystemExit(0 if result.testsRun > 0 and result.wasSuccessful() else 1)
