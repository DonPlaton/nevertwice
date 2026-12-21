"""A newly reachable SQLite tier must not hide subsequent canonical graph writes."""
import sys
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import _env_guard  # noqa: F401,E402
from _sandbox import make_sandbox  # noqa: E402
from nevertwice import api, memory_hook as m  # noqa: E402

make_sandbox(m, offline=True)
api.remember("Index bootstrap fixture", project="audit", embed=False,
             description="Bootstrap the actual SQLite graph tier.", entities=["bootstrap"])
assert m._sibling("index_sqlite").graph_index_ready()
with patch.object(m, "embed_text", side_effect=AssertionError("graph refresh embedded")), \
        patch.object(m, "generate_json", side_effect=AssertionError("graph refresh extracted")), \
        patch.object(m, "_iter_all_notes", side_effect=AssertionError("single write rebuilt the entire graph")):
    stem = m.write_typed_note("Patterns", {"title": "Incremental graph fixture", "description": "Bounded graph update.",
                             "entities": ["source"], "relations": [{"rel": "uses", "target": "streaming"}]},
                             "audit", "2026-10-01", [], "pattern")
    assert stem
    edges = api.related_by("source", project="audit")
    assert any(e["rel"] == "uses" and e["target"] == "streaming" for e in edges), "indexed graph lost a canonical edge"
    assert api.related_by("source", project="foreign") == []
print("R4 reachable graph tier: canonical incremental write remains visible without model work or full scan")
