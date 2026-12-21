"""General dialogue must not acquire incidental code literals in derived notes.

Exercise capture, canonical notes and episodes. Only the remote extractor is a
fixed boundary response; note writing, literal verification and storage are real.
The coding salvage contract and explicitly named unique literals remain intact.
"""
from __future__ import annotations

import copy
import os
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
    print(("PASS " if condition else "FAIL ") + label)
    passed += int(condition)
    failed += int(not condition)


dialogue = (
    "user: My pottery class membership is Cedar-42. I enjoy pottery classes. "
    "I make pottery gifts for friends on weekends. "
    "My unrelated reading reminder says [chapter two]."
)
response = {
    "project_relevant": True, "session_summary": "Pottery membership and hobbies",
    "tags": ["pottery"], "patterns": [], "mistakes": [],
    "decisions": [{"title": "Pottery membership",
                   "description": "I attend pottery classes and enjoy this hobby.",
                   "facts": ["Cedar-42", "Invented-999"]}],
    "context_update": "",
}

for mode in ("all", "code"):
    vault = make_sandbox(m, offline=True)
    with patch.dict(os.environ, {"NEVERTWICE_EXTRACT_MODE": mode}), \
            patch.object(m, "generate_json", lambda *a, **k: copy.deepcopy(response)):
        m.process_session("literal-scope", str(HERE.parent), "", "ingest", {},
                          transcript_text=dialogue, project_override="ceramics",
                          timestamp="2026-10-01")
    notes = list((vault / "Decisions").glob("*.md"))
    check(f"{mode}: typed note is actually written", len(notes) == 1)
    text = notes[0].read_text(encoding="utf-8") if notes else ""
    check(f"{mode}: explicitly named unique fact survives", "Cedar-42" in text)
    check(f"{mode}: non-verbatim model fact is refused", "Invented-999" not in text)
    if mode == "all":
        check("all: incidental make prose is not a code fact", "make pottery gifts" not in text)
        check("all: incidental bracket annotation is not a note fact", "[chapter two]" not in text)
        episodes = "\n".join(p.read_text(encoding="utf-8")
                             for p in (vault / "Episodes").glob("*.md"))
        check("all: complete original statement remains canonical", dialogue[6:] in episodes)
        check("all: source still retains incidental literal", "[chapter two]" in episodes)
    else:
        check("code: existing literal salvage remains active", "make pottery gifts" in text)
        check("code: episodic capture stays disabled", not list((vault / "Episodes").glob("*.md")))

print(f"All-domain literal scope: {passed} passed, {failed} failed")
raise SystemExit(bool(failed))
