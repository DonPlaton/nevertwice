"""R4 public writes preserve immediate entity/relation lookup with no model calls."""
import sys
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import _env_guard  # noqa: F401,E402
from _sandbox import make_sandbox  # noqa: E402
from nevertwice import api, memory_hook as m  # noqa: E402

make_sandbox(m, offline=True)
with patch.object(m, "embed_text", side_effect=AssertionError("opt-out embedded")), \
        patch.object(m, "generate_json", side_effect=AssertionError("agent write extracted")):
    first = api.remember("Bounded fixture memory", project="audit", type="mistake", embed=False,
                         description="Fixture memory limit.", entities=["memory"],
                         relations=[{"rel": "fixed-by", "target": "chunking"}])
    assert first
    assert m._sibling("index_sqlite").graph_index_ready()
    second = api.remember("Chunking fixture", project="audit", embed=False,
                          description="Use bounded chunks.", entities=["chunking"],
                          relations=[{"rel": "uses", "target": "streaming"}])
    edges = api.related_by("memory", project="audit")
    assert any(e["rel"] == "fixed-by" and e["target"] == "chunking" for e in edges)
    edges = api.related_by("chunking", project="audit")
    assert any(e["rel"] == "uses" and e["target"] == "streaming" for e in edges)
    graph = api.relation_graph(project="audit")
    assert "memory" in graph and "chunking" in graph
    assert any(h["stem"] == second for h in api.recall("bounded chunks", "audit", rerank=False, xrerank=False))
print("R4 public text-only writes: indexed graph and recall parity passed")
