"""P1: zero-score source context survives only beside an actually delivered anchor.

Retrieval, canonical rendering, hook assembly and prompt dedup are real. Route,
provider and project-discovery boundaries are controlled in disposable stores.
"""
from __future__ import annotations

import io
import json
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import _env_guard  # noqa: F401, E402 - arm isolation before helper or product imports
from _test_episode_context_delivery import DeliveryFixture, PROJECT, WITNESS  # noqa: E402
from nevertwice import memory_hook as m  # noqa: E402


class ContextDeliveryHooks(DeliveryFixture):
    def prepare_hook(self, *, budget=2200):
        self.stack.enter_context(patch.multiple(
            m, INJECT_CONTEXT=True, INJECT_BUDGET_CHARS=budget, INJECT_CROSS_PROJECT=False,
            INJECT_USER_MODEL=False, INJECT_RECEIPT=False, INJECT_MIN_VALUE=0.8,
            STALE_CHECK=False, RETRIEVAL_TOP_K=2, RELATION_EXPAND=0, GRAPH_HOPS=0,
            PROMPT_RECALL_ENABLED=True, PROMPT_RECALL_K=2, PROMPT_RECALL_MIN_VALUE=0.8,
            PROMPT_RECALL_MAX_PER_SESSION=6, PROMPT_RECALL_MIN_CHARS=1))
        self.stack.enter_context(patch.object(m, "is_tracked_project", return_value=True))
        self.stack.enter_context(patch.object(m, "derive_project_from_cwd", return_value=PROJECT))

    def emit(self, event="prompt", sid="delivery-session"):
        output = io.StringIO()
        with redirect_stdout(output):
            if event == "prompt":
                m.emit_prompt_recall(str(self.vault), self.query, sid)
            else:
                m.emit_session_start_context(str(self.vault))
        text = output.getvalue().strip()
        return json.loads(text)["hookSpecificOutput"]["additionalContext"] if text else ""

    def test_real_prompt_hook_delivers_short_answer_through_nonzero_value_gate(self):
        self.install()
        self.prepare_hook()
        payload = self.emit()
        self.assertIn(WITNESS, payload)
        self.assertIn(self.answer_desc, payload)
        self.assertLessEqual(len(payload), 2200)
        state = m._load_prompt_recall_state("delivery-session")
        self.assertIn(self.head, state["injected"])
        self.assertIn(self.answer, state["injected"])
        self.assertEqual(self.embed.call_count, 0)

    def test_real_session_start_hook_delivers_the_same_source_pair(self):
        self.install()
        self.prepare_hook()
        card = self.vault / "Context" / f"{PROJECT}.md"
        card.parent.mkdir(exist_ok=True)
        card.write_text(self.query, encoding="utf-8")
        payload = self.emit(event="session")
        self.assertIn(WITNESS, payload)
        self.assertIn(self.answer_desc, payload)
        self.assertLessEqual(len(payload), 2200)

    def test_seen_anchor_cannot_leave_a_fresh_orphan_context_child(self):
        self.install()
        self.prepare_hook()
        m._save_prompt_recall_state("seen-anchor", {"count": 0, "injected": [self.head]})
        payload = self.emit(sid="seen-anchor")
        self.assertNotIn(self.answer_desc, payload)
        self.assertNotIn(self.answer, m._load_prompt_recall_state("seen-anchor")["injected"])

    def test_budget_refusal_never_serves_or_watermarks_an_orphan_child(self):
        self.install()
        self.prepare_hook()
        for budget in (100, 180, 260, 340):
            with self.subTest(budget=budget), patch.object(m, "INJECT_BUDGET_CHARS", budget):
                sid = f"budget-{budget}"
                payload = self.emit(sid=sid)
                self.assertLessEqual(len(payload), budget)
                if self.answer_desc in payload:
                    self.assertIn(WITNESS, payload, "budget dropped anchor but delivered its child")
                state = m._load_prompt_recall_state(sid)
                if self.answer in state["injected"]:
                    self.assertIn(self.answer_desc, payload)
                    self.assertIn(WITNESS, payload)

    def test_deleted_anchor_cannot_emit_context_from_cached_metadata(self):
        self.install()
        self.prepare_hook()
        (self.vault / self.sources[self.head]["episode_source"]).unlink()
        payload = self.emit(sid="deleted-anchor")
        self.assertNotIn(WITNESS, payload)
        self.assertNotIn(self.answer_desc, payload)
        state = m._load_prompt_recall_state("deleted-anchor")
        self.assertNotIn(self.head, state["injected"])
        self.assertNotIn(self.answer, state["injected"])


if __name__ == "__main__":
    result = unittest.main(verbosity=2, exit=False).result
    raise SystemExit(0 if result.testsRun > 0 and result.wasSuccessful() else 1)
