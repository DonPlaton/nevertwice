"""R4: embedding opt-out still publishes searchable text without model work."""
from __future__ import annotations

import copy
import sys
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import _env_guard  # noqa: F401,E402
from _sandbox import make_sandbox  # noqa: E402
from nevertwice import api, memory_hook as m  # noqa: E402

passed = failed = 0


def check(label, condition):
    global passed, failed
    print(("  ok   " if condition else "  FAIL ") + label)
    passed += bool(condition)
    failed += not condition


vault = make_sandbox(m, offline=True)
prior = {"existing-fixture": {"ntype": "pattern", "project": "other", "title": "Existing",
                              "desc": "Prior evidence", "prevention": "", "recurrence": 3,
                              "vec": [0.2, 0.8], "confidence": 0.7}}
m.save_embed_cache(copy.deepcopy(prior))
m.save_embed_meta({"model": "previous-embedding-space", "prefixed": True})
prior_meta = copy.deepcopy(m.load_embed_meta())

with patch.object(m, "embed_text", side_effect=AssertionError("embedding opt-out called a model")) as embedding, \
        patch.object(m, "generate_json", side_effect=AssertionError("agent-supplied note called extraction")) as extraction:
    stem = api.remember("Exact invoice protocol", project="audit", embed=False,
                        description="The invoice fixture marker is cobalt-cedar-718.",
                        prevention="Bind values using placeholders.")
    rows = api.recall("cobalt-cedar-718", "audit", k=5, rerank=False, xrerank=False)
    check("single opt-out write is immediately lexically recallable", any(r["stem"] == stem for r in rows))
    cache = m.load_embed_cache()
    check("new cache entry stores exact text without a vector", stem in cache and
          cache[stem].get("desc") == "The invoice fixture marker is cobalt-cedar-718." and not cache[stem].get("vec"))
    check("unrelated ranking metadata and vectors are unchanged", cache.get("existing-fixture") == prior["existing-fixture"])
    check("text registration does not relabel the existing embedding space", m.load_embed_meta() == prior_meta)
    aligned = api.remember_lessons_aligned([
        {"title": "Batch amber", "description": "Batch evidence amber-willow-349."},
        {"title": ""},
        {"title": "Batch violet", "description": "Batch evidence violet-spruce-652."},
    ], project="audit", embed=False)
    check("batch alignment preserves a rejected input slot", len(aligned) == 3 and aligned[1] is None)
    for index, marker in ((0, "amber-willow-349"), (2, "violet-spruce-652")):
        hits = api.recall(marker, "audit", k=5, rerank=False, xrerank=False)
        check(f"batch input {index} is immediately recallable", any(h["stem"] == aligned[index] for h in hits))
    check("opt-out writes and lexical reads make no model calls", embedding.call_count == extraction.call_count == 0)

# Reset process-local state and read the journal from disk, without embedding.
m._rebase_vault(vault)
with patch.object(m, "embedder_available", return_value=False):
    rows = api.recall("cobalt-cedar-718", "audit", k=5, rerank=False, xrerank=False)
check("text registration survives a cache-state reload", any(r["stem"] == stem for r in rows))
print(f"\nR4 no-embedding recall: {passed} passed, {failed} failed")
raise SystemExit(bool(failed))
