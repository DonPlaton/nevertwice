"""Assistant fallback parity with episode-src-* and pure query tokenization."""
from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import _env_guard  # noqa: F401,E402
from _sandbox import make_sandbox  # noqa: E402
from nevertwice import memory_hook as m, memory_search as search  # noqa: E402

passed = failed = 0


def check(label: str, condition: bool, detail: str = "") -> None:
    global passed, failed
    print(("  ok   " if condition else "  FAIL ") + label
          + (f" [{detail}]" if not condition and detail else ""))
    passed += int(bool(condition))
    failed += int(not condition)


# F4: In a project holding an episode-src-* fragment and ONLY [Assistant context]
# episodes (no confirmed episode-* or typed notes), search_core must keep assistant
# fallback enabled (matching index_sqlite._where's exclusion of episode-src-*).
vault = make_sandbox(m, offline=True)
src_stem = "episode-src-" + "a" * 32 + "-" + "b" * 32
asst_stem = "episode-2026-10-02-proj-1"
asst_desc = "[Date: 2026-10-02] [Assistant context] Use blue widget calibration profile B."
cache = {
    src_stem: {
        "ntype": "source",
        "project": "demo",
        "title": "User source",
        "desc": "User mentioned blue widget.",
        "prevention": "",
        "vec": [1.0, 0.0],
    },
    asst_stem: {
        "ntype": "pattern",
        "project": "demo",
        "title": "Assistant reply",
        "desc": asst_desc,
        "prevention": "",
        "vec": [1.0, 0.0],
    },
}
m.save_embed_cache(cache)

captured = {}
orig_complete = m._complete_episode_context


def spy_complete(hits, query, project, k, *, candidates=None, allow_assistant_fallback=False):
    captured["allow_assistant_fallback"] = allow_assistant_fallback
    return orig_complete(hits, query, project, k, candidates=candidates,
                        allow_assistant_fallback=allow_assistant_fallback)


with patch.object(m, "embed_cache_usable", return_value=True), \
        patch.object(m, "embedder_available", return_value=True), \
        patch.object(m, "embed_text", return_value=[1.0, 0.0]), \
        patch.object(m, "_complete_episode_context", side_effect=spy_complete):
    hits, _mode = search.search_core("blue widget profile", project="demo", k=5)

check("F4: search_core ignores episode-src-* when computing allow_assistant_fallback",
      captured.get("allow_assistant_fallback") is True, repr(captured))
check("F4: assistant-only project still returns its sole assistant episode",
      any(h["stem"] == asst_stem for h in hits), repr([h["stem"] for h in hits]))

# Residual query-token purity: no domain/benchmark synonym injection
t_status = search._query_tokens("What is my relationship status?")
check("no injected 'singl' for relationship status query",
      "singl" not in t_status, repr(t_status))
check("no injected 'breakup' for relationship status query",
      "breakup" not in t_status, repr(t_status))
t_move = search._query_tokens("Where did I move from?")
check("no injected 'countri' for move-from query",
      "countri" not in t_move, repr(t_move))
check("explicit 'single' stays searchable",
      "singl" in search._query_tokens("Am I single?"))
check("explicit 'country' stays searchable",
      "countri" in search._query_tokens("Which country did I move from?"))

print(f"{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
