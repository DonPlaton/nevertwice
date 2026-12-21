"""Russian conditional requests do not authorize prior assistant artifacts.

Requirement-derived intent and scoped-source checks only. The standalone role
policy is loaded without importing the engine, providers or configured memory.
"""
from __future__ import annotations

from copy import deepcopy
import importlib.util
from pathlib import Path
import sys
import unittest


HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
import _env_guard  # noqa: F401,E402 - required before loading project code

SPEC = importlib.util.spec_from_file_location(
    "prior_assistant_conditionals_policy", ROOT / "nevertwice/evidence.py")
assert SPEC is not None and SPEC.loader is not None
evidence = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(evidence)


AFTER_VERB_REQUESTS = (
    "Ты составил бы для меня список материалов?",
    "Вы дали бы мне перечень?",
    "Ты предоставила бы мне список?",
    "ВЫ ПЕРЕЧИСЛИЛИ БЫ МАТЕРИАЛЫ?",
    "Ты\tсоставил\nбы список материалов?",
)
BEFORE_SUBJECT_OR_VERB_REQUESTS = (
    "Что бы ты составил для меня?",
    "Что бы вы перечислили для нового проекта?",
    "КАКОЙ ПЕРЕЧЕНЬ БЫ ВЫ ДАЛИ МНЕ?",
    "Что БЫ\tТЫ\nпредоставил мне?",
    "Ты бы составил для меня список?",
    "Вы  бы\tперечислили материалы?",
)
PAST_ARTIFACT_REQUESTS = (
    "Что ты составил для меня раньше?",
    "Что вы ранее перечислили в перечне?",
    "Что ты предоставила мне раньше?",
    "Какой перечень вы дали мне в прошлой беседе?",
    "ЧТО ВЫ РАНЕЕ СОСТАВИЛИ ДЛЯ МЕНЯ?",
    "Что\tты\nперечислил раньше?",
)
SEPARATE_SENTENCE_PAST_REQUESTS = (
    "Я бы проверил материалы позже. Что ты составил для меня раньше?",
    "Я бы сверил материалы позже! Что вы перечислили в прошлой беседе?",
    "Что ты предоставила мне раньше? Я бы сверил это завтра.",
    "Я бы проверил это позже.\nЧТО ВЫ РАНЕЕ СОСТАВИЛИ ДЛЯ МЕНЯ?",
)


class PriorAssistantConditionals(unittest.TestCase):
    def test_conditional_after_past_form_is_a_new_request(self):
        for query in AFTER_VERB_REQUESTS:
            with self.subTest(query=query):
                self.assertFalse(evidence.allows_assistant_evidence(query),
                                 "a polite conditional request was mistaken for a past artifact")

    def test_conditional_before_subject_or_verb_is_a_new_request(self):
        for query in BEFORE_SUBJECT_OR_VERB_REQUESTS:
            with self.subTest(query=query):
                self.assertFalse(evidence.allows_assistant_evidence(query),
                                 "a conditional request does not establish a prior artifact")

    def test_genuine_past_artifacts_remain_eligible(self):
        for query in PAST_ARTIFACT_REQUESTS:
            with self.subTest(query=query):
                self.assertTrue(evidence.allows_assistant_evidence(query))

    def test_unrelated_conditional_in_another_sentence_does_not_hide_the_past(self):
        for query in SEPARATE_SENTENCE_PAST_REQUESTS:
            with self.subTest(query=query):
                self.assertTrue(evidence.allows_assistant_evidence(query),
                                "an unrelated sentence suppressed the actual past-artifact request")

    def test_scoped_source_eligibility_keeps_attribution_and_confirmation_boundary(self):
        sources = [
            ("confirmed-user", {
                "project": "conditional_contract", "confidence": 0.9,
                "desc": "[Date: 2026-10-30 | Speaker: user] I have not selected a route.",
            }),
            ("attributed-assistant", {
                "project": "conditional_contract", "confidence": 0.55,
                "desc": "[Date: 2026-10-30] [Assistant context — NOT a confirmed user fact] "
                        "I drafted an unconfirmed list of possible routes.",
            }),
        ]
        before = deepcopy(sources)
        expected = [(query, {"confirmed-user"})
                    for query in AFTER_VERB_REQUESTS + BEFORE_SUBJECT_OR_VERB_REQUESTS]
        expected += [(query, {"confirmed-user", "attributed-assistant"})
                     for query in PAST_ARTIFACT_REQUESTS + SEPARATE_SENTENCE_PAST_REQUESTS]
        for query, identities in expected:
            with self.subTest(query=query):
                selected = evidence.select_candidates(sources, query)
                self.assertEqual({identity for identity, _ in selected}, identities)
                self.assertEqual(sources, before, "eligibility mutated source attribution or confidence")
                for identity, record in selected:
                    self.assertEqual(record["project"], "conditional_contract")
                    if identity == "attributed-assistant":
                        self.assertEqual(record["confidence"], 0.55)
                        self.assertIn("[Assistant context", record["desc"])
                        self.assertIn("NOT a confirmed user fact", record["desc"])
                        self.assertNotIn("Speaker: user", record["desc"])


if __name__ == "__main__":
    result = unittest.main(verbosity=2, exit=False).result
    raise SystemExit(0 if result.testsRun > 0 and result.wasSuccessful() else 1)
