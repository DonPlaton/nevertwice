"""The selected memory domain must not depend on an extractor's source filename.

Auto classifies transcript content. Explicit code/all overrides it. An automatic
classification preserves the extractor's relevance verdict; explicit all retains
the existing override. The same cases run through an adapter and through an
identical callable bearing the built-in extractor's filename.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(HERE), str(ROOT)]
import _env_guard  # noqa: F401,E402
from _sandbox import make_sandbox  # noqa: E402
from nevertwice import memory_hook as m  # noqa: E402

passed = failed = 0


def check(label: str, condition: bool, detail: str = "") -> None:
    global passed, failed
    print(("  ok   " if condition else "  FAIL ") + label
          + (f" [{detail}]" if not condition else ""))
    passed += int(condition)
    failed += int(not condition)


code = "user: Review build.py and fix the compiler.\n```python\ndef build(): pass\n```"
personal = "user: I moved to Chile in April."
cases = [("auto", code, False, False), ("auto", personal, True, False),
         ("code", personal, False, False), ("all", code, True, True)]

for mode, transcript, want_all, want_relevant in cases:
    for source in ("adapter.py", "_engine_store.py"):
        make_sandbox(m, offline=True)
        prompts = []

        def extractor(prompt, project=None):
            prompts.append(prompt)
            return {"project_relevant": False, "session_summary": "No durable lesson",
                    "patterns": [], "mistakes": [], "decisions": []}

        # Changing a callable's provenance must not change the pipeline it drives.
        # Both callables return the same response; all mode/relevance logic is real.
        extractor.__code__ = extractor.__code__.replace(co_filename=source)
        log = []
        with patch.dict(os.environ, {"NEVERTWICE_EXTRACT_MODE": mode}), \
                patch.object(m, "generate_json", extractor):
            m.process_session("mode-contract", str(ROOT), "", "ingest", {},
                              transcript_text=transcript, project_override="audit",
                              timestamp="2026-10-01", run_log=log)
        label = f"{mode}, {'code' if transcript == code else 'personal'}, {source}"
        got_all = bool(prompts) and "MODE: ALL-DOMAIN" in prompts[0]
        check(f"{label}: prompt follows the selected domain", got_all == want_all,
              f"all-domain prompt={got_all}, expected={want_all}")
        relevant = log[-1].get("relevant") if log else None
        check(f"{label}: relevance follows the declared policy",
              relevant is want_relevant, f"relevant={relevant}, expected={want_relevant}")

print(f"\nMode parity: {passed} passed, {failed} failed")
raise SystemExit(bool(failed))
