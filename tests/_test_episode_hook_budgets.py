"""R5: restored evidence stays bounded and only delivered facts enter dedup state."""
from __future__ import annotations

import contextlib
import io
import json
import sys
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import _env_guard  # noqa: F401,E402
from _sandbox import make_sandbox  # noqa: E402
from nevertwice import episodic_store, memory_hook as m  # noqa: E402

passed = failed = 0


def check(label, condition):
    global passed, failed
    print(("  ok   " if condition else "  FAIL ") + label)
    passed += bool(condition)
    failed += not condition


vault = make_sandbox(m, offline=True)
records = [(f"episode-2026-10-01-budget-{i}", "pattern", "audit", f"Evidence fixture {i}",
            f"[Date: 2026-10-01 | Speaker: user] Marker amber-willow-{i}. " + "Useful evidence. " * 40,
            "", 0.9) for i in range(3)]
episodic_store.persist(vault, "budget-session", "audit", records, {})
entries = episodic_store.load(vault)
hits = [m._hit(stem, row) for stem, row in entries.items()]

for budget in (0, 80, 200, 350, 900, 2200):
    for event in ("session", "prompt"):
        output, states = io.StringIO(), []
        with patch.multiple(m, INJECT_CONTEXT=True, INJECT_BUDGET_CHARS=budget,
                            INJECT_CROSS_PROJECT=False, INJECT_USER_MODEL=False,
                            INJECT_RECEIPT=False, STALE_CHECK=False, PROMPT_RECALL_ENABLED=True,
                            PROMPT_RECALL_MIN_VALUE=0.0, PROMPT_RECALL_MAX_PER_SESSION=6), \
                patch.object(m, "is_tracked_project", return_value=True), \
                patch.object(m, "derive_project_from_cwd", return_value="audit"), \
                patch.object(m, "ensure_scale_index"), patch.object(m, "scale_index_ready", return_value=False), \
                patch.object(m, "load_embed_cache", return_value={}), \
                patch.object(m, "retrieve_relevant", return_value=hits) as retrieve, \
                patch.object(m, "recall_notice", return_value=""), \
                patch.object(m, "_is_trivial_prompt", return_value=False), \
                patch.object(m, "_load_prompt_recall_state", return_value={"count": 0, "injected": []}), \
                patch.object(m, "_save_prompt_recall_state", side_effect=lambda sid, state: states.append(state.copy())), \
                patch.object(m, "_prune_prompt_recall_state"), patch.object(m, "_record_recall_saving"), \
                patch.object(m, "embed_text", side_effect=AssertionError("formatting called embedding")), \
                patch.object(m, "generate_json", side_effect=AssertionError("formatting called extraction")), \
                contextlib.redirect_stdout(output):
            if event == "session":
                m.emit_session_start_context(str(vault))
            else:
                m.emit_prompt_recall(str(vault), "Remember the fixture evidence for the next change.", "fixture-session")
        raw = output.getvalue().strip()
        payload = json.loads(raw)["hookSpecificOutput"]["additionalContext"] if raw else ""
        check(f"{event}/{budget}: whole payload respects the existing ceiling", len(payload) <= budget)
        if budget == 0:
            check(f"{event}/{budget}: disabled budget does no retrieval", retrieve.call_count == 0)
        for i in range(3):
            title_present = f"Evidence fixture {i}" in payload
            marker_present = f"amber-willow-{i}" in payload
            check(f"{event}/{budget}: episode {i} has evidence or is omitted", not title_present or marker_present)
        if event == "prompt":
            delivered = {stem for i, stem in enumerate(entries) if f"amber-willow-{i}" in payload}
            recorded = set(states[-1].get("injected", [])) if states else set()
            check(f"{event}/{budget}: dedup records only delivered evidence", recorded == delivered)

# A stale candidate with no canonical source is not a successful delivery.
for path in (vault / "Episodes").glob("*.md"):
    path.unlink()
output = io.StringIO()
with patch.multiple(m, INJECT_CONTEXT=True, INJECT_BUDGET_CHARS=2200,
                    INJECT_CROSS_PROJECT=False, PROMPT_RECALL_ENABLED=True), \
        patch.object(m, "is_tracked_project", return_value=True), \
        patch.object(m, "derive_project_from_cwd", return_value="audit"), \
        patch.object(m, "_is_trivial_prompt", return_value=False), \
        patch.object(m, "_load_prompt_recall_state", return_value={"count": 0, "injected": []}), \
        patch.object(m, "ensure_scale_index"), patch.object(m, "scale_index_ready", return_value=False), \
        patch.object(m, "load_embed_cache", return_value={}), patch.object(m, "retrieve_relevant", return_value=hits), \
        patch.object(m, "recall_notice", return_value=""), \
        patch.object(m, "_save_prompt_recall_state") as save, \
        patch.object(m, "_record_recall_saving"), contextlib.redirect_stdout(output):
    m.emit_prompt_recall(str(vault), "Remember the fixture evidence for the next change.", "deleted-session")
check("missing sources produce no prompt payload and no delivered watermark", not output.getvalue().strip() and save.call_count == 0)
print(f"\nR5 budgets and delivery: {passed} passed, {failed} failed")
raise SystemExit(bool(failed))
