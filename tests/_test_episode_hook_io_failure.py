"""A hook abstains if the canonical episode directory cannot be enumerated."""
import sys
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import _env_guard  # noqa: F401,E402
from _sandbox import make_sandbox  # noqa: E402
from nevertwice import episodic_store, memory_hook as m  # noqa: E402

make_sandbox(m, offline=True)
hit = {"stem": "episode-2026-10-01-io-0", "title": "Unavailable fixture", "ntype": "pattern",
       "project": "audit", "episode_project": "audit", "recurrence": 1}
with patch.object(Path, "glob", side_effect=PermissionError("fixture directory unavailable")), \
        patch.object(m, "embed_text", side_effect=AssertionError("hook called embedding")):
    assert episodic_store.find(m.VAULT, hit["stem"]) is None
    assert m._fact_line(hit) == ""
    assert m._cross_line(hit) == ""
print("R5 unavailable source directory: safe abstention passed")
