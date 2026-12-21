"""Recall and episodic evidence must not invent facts about a speaker.

These counterexamples are independent of benchmark answers: moving does not imply
a particular country, one person's choice says nothing about another's choice,
and single parenthood does not establish current relationship status.
"""
from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _env_guard  # noqa: F401,E402 - isolate before importing the engine

from nevertwice import episodic, memory_search as search  # noqa: E402

passed = failed = 0


def check(label: str, condition: bool, detail: str = "") -> None:
    global passed, failed
    print(("  ok   " if condition else "  FAIL ") + label
          + (f" [{detail}]" if not condition else ""))
    passed += int(condition)
    failed += int(not condition)


for question in ("Where did I move from?", "Where did Morgan move from?"):
    tokens = search._query_tokens(question)
    check(f"{question}: no unmentioned country enters the query",
          "sweden" not in tokens, repr(tokens))
check("an explicitly named country stays searchable",
      "sweden" in search._query_tokens("When did I move from Sweden?"))

for statement in ("I chose a school.", "I applied for a permit.",
                  "I am looking into a new job.", "I'm looking into a new job."):
    text = f"Morgan: {statement}\nRiley: I did too."
    chunks = "\n".join(episodic.extract_episodic_chunks(text, "2026-10-01"))
    check(f"{statement}: another speaker's choice is not fabricated",
          "has not chosen or considered" not in chunks and statement in chunks, chunks)
    check("both speakers remain attributed",
          "Speaker: Morgan" in chunks and "Speaker: Riley" in chunks, chunks)

for statement in ("As a single parent, I am dating someone.",
                  "After a tough breakup I remarried."):
    chunks = "\n".join(episodic.extract_episodic_chunks(
        f"user: {statement}", "2026-10-01"))
    check("relationship status is not inferred from parenthood or an earlier breakup",
          "[relationship status: single]" not in chunks and statement in chunks, chunks)

# Exercise the real ranking/formatting path with a controlled cache. The only
# substituted boundaries are storage and embedding availability; no model or live
# store is needed to check that a returned description preserves its evidence.
notes = {
    "morgan": {"vec": [1.0, 0.0], "project": "people", "ntype": "decision",
               "title": "Morgan origin", "desc": "Morgan's home country, Norway."},
    "riley": {"vec": [1.0, 0.0], "project": "people", "ntype": "decision",
              "title": "Riley origin", "desc": "Riley returned to their home country."},
}
with patch.object(search.m, "load_embed_cache", return_value=notes), \
        patch.object(search.m, "embedder_available", return_value=False):
    results, mode = search.search_core("home country", "people", k=10,
                                       rerank=False, xrerank=False)
check("the mixed-speaker fixture reaches recall", len(results) == 2, repr(results))
for result in results:
    check(f"{result['stem']}: recall preserves the stored description",
          result["description"] == notes[result["stem"]]["desc"], repr(result))

print(f"\nEvidence integrity: {passed} passed, {failed} failed")
raise SystemExit(bool(failed))
