"""P3/P4 writer-instruction contract and optional-empty-field compatibility.

These checks prove exact instructions reach the existing writer and that compact
JSON defaults preserve real stored evidence. They do not prove model truthfulness.
Only the extractor/provider boundaries and explicit feature options are controlled.
"""
from __future__ import annotations

import copy
import hashlib
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import _env_guard  # noqa: F401,E402
from _sandbox import make_sandbox  # noqa: E402
from nevertwice import episodic_store, memory_hook as m, modes  # noqa: E402

EXPECTED_RUBRIC = (
    "\nMODE: ALL-DOMAIN (personal, conversational, technical):\n"
    "- project_relevant: true for facts/events/dates/quantities/preferences/plans/state updates. "
    "Use decisions; habits/lists -> patterns.\n"
    "- Keep who said what about whom; separate statement date from event date. Preserve negation, "
    "tentative plans, historical scope and uncertainty. Never infer origin, relationship status or unknown dates.\n"
    "- [Confirmed fact] only for explicit speaker assertions; assistant speech/estimates -> "
    "[Hypothetical / Assistant suggestion]. Reports are attributed claims, not independent verification.\n"
    "- supersedes/contradicts: exact prior title only for explicit correction/update of the same "
    "speaker, subject and state/event. Different people/events or unclear links stay separate.\n"
    "- Copy item-supported verbatim facts; keep unique literals. Omit empty optional item fields; "
    "concise descriptions, no repeated prose.\n"
)
CODE_PROMPT_SHA256 = "f6ee7c5fa9decd16a0e0d6e8b9f02172b6457e7c3993da612970c91cec944153"
FIXED_CWD = "D:/fixtures/all-domain-rubric"
PROJECT = "rubric_contract"
DAY = "2026-10-16"
USER_SENTENCE = "The cedarrelay637 queue uses a single writer and preserves RUNE-743."
ASSISTANT_SENTENCE = "Treat a retry as a state transition."
TRANSCRIPT = f"user: {USER_SENTENCE}\nassistant: {ASSISTANT_SENTENCE}"
MINIMAL = {
    "project_relevant": True,
    "session_summary": "Recorded the queue writer rule.",
    "patterns": [], "mistakes": [],
    "decisions": [{"title": "Cedarrelay writer rule", "description": USER_SENTENCE}],
}
FILLED = {
    **MINIMAL, "project": PROJECT, "context_update": "", "tags": [],
    "decisions": [{**MINIMAL["decisions"][0], "facts": [], "prevention": "",
                   "supersedes": "", "contradicts": "", "resolves": "",
                   "entities": [], "relations": [], "entity_types": {},
                   "confidence": None, "principle": "", "valid_from": ""}],
}


def capture_fixture(mode, response):
    """Return the actual prompt, source tree and cache from one fixed capture."""
    vault = make_sandbox(m, offline=True)
    with patch.dict(os.environ, {"NEVERTWICE_EXTRACT_MODE": mode,
                                 "NEVERTWICE_PROFILE": "coding",
                                 "NEVERTWICE_EPISODIC_INDEX": "1"}), \
            patch.object(m, "PRINCIPLE_FIELD", False), \
            patch.object(m, "generate_json", return_value=copy.deepcopy(response)) as generated:
        captured = m.process_session("rubric-contract-case", FIXED_CWD, "", "ingest", {},
                                     transcript_text=TRANSCRIPT, project_override=PROJECT,
                                     timestamp=DAY, agent="fixture-agent")
    if not captured:
        raise AssertionError("fixed capture did not complete")
    if generated.call_count != 1:
        raise AssertionError(f"fixed nonempty extraction made {generated.call_count} model calls")
    prompt = generated.call_args.args[0]
    canonical = {}
    for folder in ("Patterns", "Mistakes", "Decisions", "Episodes", "Sessions", "Context"):
        for path in (vault / folder).rglob("*.md"):
            canonical[path.relative_to(vault).as_posix()] = path.read_bytes()
    return prompt, canonical, m.load_embed_cache(), episodic_store.load(vault)


class AllDomainEvidenceRubric(unittest.TestCase):
    def test_all_domain_rubric_matches_reviewed_evidence_and_compaction_contract(self):
        self.assertEqual(len(EXPECTED_RUBRIC), 895)
        self.assertLess(len(EXPECTED_RUBRIC), 900)
        self.assertEqual(modes.mode_prompt_rubric("all"), EXPECTED_RUBRIC)

    def test_unsupported_inference_and_unconditional_replacement_are_not_instructions(self):
        rubric = modes.mode_prompt_rubric("all")
        self.assertNotIn("mentioned or implied", rubric)
        self.assertNotIn("When a user updates a count or state, set", rubric)
        self.assertIn("same speaker, subject and state/event", rubric)
        self.assertIn("Different people/events or unclear links stay separate", rubric)

    def test_assembled_all_domain_prompt_contains_the_reviewed_rubric_and_original_source(self):
        prompt, _, _, _ = capture_fixture("all", MINIMAL)
        self.assertTrue(prompt.endswith(EXPECTED_RUBRIC), "reviewed rubric did not reach the extractor")
        self.assertIn(USER_SENTENCE, prompt)
        self.assertIn(ASSISTANT_SENTENCE, prompt)
        self.assertNotIn("mentioned or implied", prompt)

    def test_fixed_code_mode_prompt_keeps_its_prechange_digest(self):
        prompt, _, _, sources = capture_fixture("code", MINIMAL)
        self.assertEqual(modes.mode_prompt_rubric("code"), "")
        self.assertEqual(hashlib.sha256(prompt.encode("utf-8")).hexdigest(), CODE_PROMPT_SHA256)
        self.assertNotIn("MODE: ALL-DOMAIN", prompt)
        self.assertEqual(sources, {}, "explicit code mode acquired episodic sources")

    def test_minimal_and_empty_filled_json_have_identical_canonical_evidence(self):
        _, minimal_files, minimal_cache, minimal_sources = capture_fixture("all", MINIMAL)
        _, filled_files, filled_cache, filled_sources = capture_fixture("all", FILLED)
        self.assertEqual(minimal_files, filled_files)
        self.assertEqual(minimal_cache, filled_cache)
        self.assertEqual(minimal_sources, filled_sources)
        self.assertEqual(len(minimal_sources), 2)
        self.assertTrue(any(USER_SENTENCE in row["desc"] and "Speaker: user" in row["desc"]
                            for row in minimal_sources.values()))
        self.assertTrue(any(ASSISTANT_SENTENCE in row["desc"] and "[Assistant context" in row["desc"]
                            and "NOT a confirmed user fact" in row["desc"]
                            for row in minimal_sources.values()))
        self.assertTrue(all(row["episode_source"] in minimal_files for row in minimal_sources.values()))
        typed = [text for path, text in minimal_files.items() if path.startswith("Decisions/")]
        self.assertEqual(len(typed), 1)
        self.assertIn(b"RUNE-743", typed[0])


if __name__ == "__main__":
    result = unittest.main(verbosity=2, exit=False).result
    raise SystemExit(0 if result.testsRun > 0 and result.wasSuccessful() else 1)
