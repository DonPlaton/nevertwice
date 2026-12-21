"""IR1: canonical role edits cannot bypass a hook's stale candidate policy.

The real SQLite candidate reader, ranking, canonical lookup, formatting and
hook output run. Only model availability and project discovery are controlled.
"""
from __future__ import annotations

import io
import json
import os
import sys
import unittest
from collections import Counter
from contextlib import ExitStack, redirect_stdout
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import _env_guard  # noqa: F401,E402 - isolate before project imports
from _sandbox import make_sandbox  # noqa: E402
from nevertwice import episodic_store as store, index_sqlite, memory_hook as m  # noqa: E402

DAY = "2026-10-24"
PROJECT = "canonical_role_review"
STEM = f"episode-{DAY}-role-source-0"
OTHER = f"episode-{DAY}-confirmed-source-0"
QUERY = "Where did I store fieldledger814?"
USER = f"[Date: {DAY} | Speaker: user] I keep fieldledger814 in the birch drawer."
EDITED_USER = f"[Date: {DAY} | Speaker: user] I moved fieldledger814 to the indigo shelf."
ASSISTANT = (f"[Date: {DAY}] [Assistant context — NOT a confirmed user fact] "
             "An unconfirmed fieldledger814 possibility is the saffron cabinet.")
CONFIRMED = f"[Date: {DAY} | Speaker: user] I checked the tripod calibration yesterday."


class HookCanonicalRole(unittest.TestCase):
    def setUp(self):
        self.vault = make_sandbox(m, prefix="hook_canonical_role_", offline=True)
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.dict(os.environ, {"NEVERTWICE_TELEMETRY_READONLY": "1"}))
        self.stack.enter_context(patch.multiple(
            m, INJECT_CONTEXT=True, INJECT_BUDGET_CHARS=2200, INJECT_CROSS_PROJECT=False,
            INJECT_USER_MODEL=False, INJECT_RECEIPT=False, INJECT_MIN_VALUE=0.0,
            STALE_CHECK=False, RETRIEVAL_TOP_K=1, RELATION_EXPAND=0, GRAPH_HOPS=0,
            PROMPT_RECALL_ENABLED=True, PROMPT_RECALL_K=1, PROMPT_RECALL_MIN_VALUE=0.0,
            PROMPT_RECALL_MAX_PER_SESSION=20, PROMPT_RECALL_MIN_CHARS=1))
        self.stack.enter_context(patch.object(m, "is_tracked_project", return_value=True))
        self.stack.enter_context(patch.object(m, "derive_project_from_cwd", return_value=PROJECT))
        self.stack.enter_context(patch.object(m, "generate_json", side_effect=AssertionError("hook called a model")))

    def seed(self, description=USER, *, other_confirmed=True):
        record = (STEM, "pattern", PROJECT, "Ledger storage evidence", description, "",
                  0.55 if "[Assistant context" in description else 0.9)
        saved = store.persist(self.vault, "role-source-session", PROJECT, [record], {})
        if other_confirmed:
            saved += store.persist(self.vault, "independent-confirmed-session", PROJECT,
                                   [(OTHER, "pattern", PROJECT, "Tripod record", CONFIRMED, "", 0.9)], {})
        m.register_note_text(saved)
        index_sqlite.build()
        self.assertTrue(m.scale_index_ready(), "fixture must use the actual ready SQLite index")
        self.sources = store.load(self.vault)
        self.path = self.vault / self.sources[STEM]["episode_source"]
        self.indexed_description = description

    def edit_canonical(self, description):
        before = self.path.read_bytes()
        old = self.sources[STEM]["desc"].encode("utf-8")
        self.assertEqual(before.count(old), 1)
        after = before.replace(old, description.encode("utf-8"))
        if "[Assistant context" in description:
            after = after.replace(b'"confidence": 0.9', b'"confidence": 0.55')
        self.path.write_bytes(after)
        self.assertEqual(store.find(self.vault, STEM)["desc"], description)
        # No cache or index refresh: both derived views still certify the old
        # generation. The other confirmed record closes assistant-only fallback.
        self.assertEqual(m.load_embed_cache()[STEM]["desc"], self.indexed_description)
        indexed = dict(index_sqlite.iter_candidates(PROJECT))
        self.assertEqual(indexed[STEM]["desc"], self.indexed_description)
        if OTHER in self.sources:
            self.assertEqual(indexed[OTHER]["desc"], CONFIRMED)

    def emit(self, event, query, suffix):
        if event == "session":
            card = self.vault / "Context" / f"{PROJECT}.md"
            card.parent.mkdir(exist_ok=True)
            card.write_text(query, encoding="utf-8")
        output = io.StringIO()
        reads = Counter()
        original_read = store._read

        def counted_read(path):
            reads[Path(path).resolve()] += 1
            return original_read(path)

        before = {p.name: p.read_bytes() for p in (self.vault / "Episodes").glob("*.md")}
        with patch.object(store, "_read", side_effect=counted_read), \
                patch.object(index_sqlite, "read_packed_scope", wraps=index_sqlite.read_packed_scope) as candidates, \
                redirect_stdout(output):
            if event == "prompt":
                m.emit_prompt_recall(str(self.vault), query, "canonical-role-" + suffix)
            else:
                m.emit_session_start_context(str(self.vault))
        self.assertGreater(candidates.call_count, 0, "hook did not read the actual stale SQLite candidates")
        self.assertEqual(reads[self.path.resolve()], 1, "reuse the existing canonical render read for role validation")
        self.assertEqual(sum(reads.values()), 1, "role validation introduced a second canonical body read/scan")
        self.assertEqual(before, {p.name: p.read_bytes() for p in (self.vault / "Episodes").glob("*.md")})
        raw = output.getvalue().strip()
        payload = json.loads(raw)["hookSpecificOutput"]["additionalContext"] if raw else ""
        self.assertLessEqual(len(payload), 2200)
        return payload

    def test_factual_hooks_exclude_a_source_edited_from_user_to_assistant(self):
        self.seed()
        self.edit_canonical(ASSISTANT)
        for event in ("prompt", "session"):
            with self.subTest(event=event):
                payload = self.emit(event, QUERY, event + "-edited-role")
                self.assertNotIn("saffron cabinet", payload,
                                 "canonical assistant body bypassed factual eligibility from the stale user index")
                self.assertNotIn("Ledger storage evidence", payload)
                if event == "prompt":
                    self.assertNotIn(STEM, m._load_prompt_recall_state("canonical-role-prompt-edited-role")["injected"])

    def test_unchanged_assistant_remains_available_for_explicit_prior_speech(self):
        self.seed(ASSISTANT)
        for event in ("prompt", "session"):
            for number, query in enumerate(("What did you mention about fieldledger814?",
                                           "Что ты говорил про fieldledger814?")):
                with self.subTest(event=event, query=query):
                    payload = self.emit(event, query, f"{event}-speech-{number}")
                    self.assertIn("saffron cabinet", payload)
                    self.assertIn("NOT a confirmed user fact", payload)
                    self.assertNotIn("Speaker: user", payload)

    def test_unchanged_confirmed_user_remains_available_to_both_hooks(self):
        self.seed()
        for event in ("prompt", "session"):
            with self.subTest(event=event):
                payload = self.emit(event, QUERY, event + "-user")
                self.assertIn("birch drawer", payload)
                self.assertIn("Speaker: user", payload)

    def test_same_role_manual_body_edit_still_serves_the_current_user_source(self):
        self.seed()
        self.edit_canonical(EDITED_USER)
        for event in ("prompt", "session"):
            with self.subTest(event=event):
                payload = self.emit(event, QUERY, event + "-same-role-edit")
                self.assertIn("indigo shelf", payload)
                self.assertNotIn("birch drawer", payload)

    def test_unchanged_assistant_only_project_keeps_its_historical_fallback(self):
        self.seed(ASSISTANT, other_confirmed=False)
        for event in ("prompt", "session"):
            with self.subTest(event=event):
                payload = self.emit(event, QUERY, event + "-assistant-only")
                self.assertIn("saffron cabinet", payload)
                self.assertIn("NOT a confirmed user fact", payload)


if __name__ == "__main__":
    result = unittest.main(verbosity=2, exit=False).result
    raise SystemExit(0 if result.testsRun > 0 and result.wasSuccessful() else 1)
