"""A context cap includes the header; a zero cap must do no retrieval work."""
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
from nevertwice import memory_hook as m  # noqa: E402

passed = failed = 0


def check(label, condition):
    global passed, failed
    print(("  ok   " if condition else "  FAIL ") + label)
    passed += int(bool(condition))
    failed += int(not condition)


def emit(project, budget):
    output = io.StringIO()
    with patch.object(m, "is_tracked_project", return_value=True), \
            patch.object(m, "derive_project_from_cwd", return_value=project), \
            patch.object(m, "INJECT_CONTEXT", True), \
            patch.object(m, "INJECT_CROSS_PROJECT", False), \
            patch.object(m, "INJECT_BUDGET_CHARS", budget), contextlib.redirect_stdout(output):
        m.emit_session_start_context(str(HERE.parent))
    raw = output.getvalue().strip()
    return json.loads(raw)["hookSpecificOutput"]["additionalContext"] if raw else ""


for project in ("audit", "long_profile_name_for_budget"):
    make_sandbox(m, offline=True)
    title = "Audit budget fixture"
    desc = f"{project} retains the complete safety lesson."
    stem = m.write_typed_note(m.TYPE_FOLDER["pattern"], {"title": title, "description": desc},
                              project, "2026-10-01", [], "pattern")
    assert stem
    m.update_embeddings([(stem, "pattern", project, title, desc, "")])
    for budget in (1, 5, 20, 26, 27, 28, 50, 80, 150, 2200):
        payload = emit(project, budget)
        check(f"{project}: complete payload {len(payload)} fits budget {budget}", len(payload) <= budget)
        if budget == 2200:
            check(f"{project}: normal budget still delivers the lesson", "complete safety lesson" in payload)
    for budget in (0, -1):
        no_work = True
        with patch.object(m, "retrieve_relevant", side_effect=AssertionError("zero-budget retrieval")), \
                patch.object(m, "ensure_scale_index", side_effect=AssertionError("zero-budget index work")):
            try:
                payload = emit(project, budget)
            except AssertionError:
                no_work, payload = False, "unexpected work"
        check(f"{project}: nonpositive budget {budget} performs no retrieval or index work", no_work)
        check(f"{project}: nonpositive budget {budget} emits no context", payload == "")

print(f"\nTiny context budget: {passed} passed, {failed} failed")
raise SystemExit(bool(failed))
