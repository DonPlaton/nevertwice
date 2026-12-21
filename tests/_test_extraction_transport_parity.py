"""Auto uses dialogue content identically for raw ingestion and hook log files."""
from __future__ import annotations

import json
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
for body, expected_all in (("I moved to Chile in April.", True),
                           ("Review build.py and fix the compiler.", False)):
    for transport in ("raw", "file"):
        vault = make_sandbox(m, offline=True)
        path = vault / "transcripts" / "session.jsonl"
        event = {"type": "user", "cwd": str(HERE.parent), "timestamp": "2026-10-01T12:00:00Z",
                 "message": {"role": "user", "content": body}}
        path.write_text(json.dumps(event) + "\n", encoding="utf-8")
        prompts = []

        def extractor(prompt, project=None):
            prompts.append(prompt)
            return {"project_relevant": False, "session_summary": "Off-topic fixture",
                    "patterns": [], "mistakes": [], "decisions": []}

        with patch.dict(os.environ, {"NEVERTWICE_EXTRACT_MODE": "auto"}), \
                patch.object(m, "generate_json", side_effect=extractor):
            m.process_session("transport", str(HERE.parent), str(path), "ingest", {},
                              transcript_text=("user: " + body) if transport == "raw" else None,
                              project_override="audit", timestamp="2026-10-01")
        actual_all = bool(prompts) and "MODE: ALL-DOMAIN" in prompts[0]
        ok = actual_all == expected_all
        passed += int(ok)
        failed += int(not ok)
        print(("  ok   " if ok else "  FAIL ") + f"{transport}: auto domain follows actual dialogue ({expected_all=})")

print(f"\nTransport parity: {passed} passed, {failed} failed")
raise SystemExit(bool(failed))
