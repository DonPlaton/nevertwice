"""R4 must retain valid vectors on identical writes and discard stale ones on edits."""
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

make_sandbox(m, offline=True)
with patch.object(m, "embed_cache_usable", return_value=True), \
        patch.object(m, "embed_text", return_value=[1.0, 0.0]):
    stem = api.remember("Vector retention fixture", project="audit",
                        description="Original amber-wharf-431 evidence.")
prior = copy.deepcopy(m.load_embed_cache()[stem])
assert prior.get("vec") == [1.0, 0.0]
meta = copy.deepcopy(m.load_embed_meta())
with patch.object(m, "embed_text", side_effect=AssertionError("explicit opt-out called embedding")) as model:
    again = api.remember("Vector retention fixture", project="audit", embed=False,
                         description="Original amber-wharf-431 evidence.")
    assert again == stem, "an identical write must reuse its canonical identity"
    assert m.load_embed_cache()[stem].get("vec") == prior["vec"], "opt-out discarded an unchanged valid vector"
    assert m.load_embed_meta() == meta, "opt-out relabelled the vector space"
    edited = api.remember("Vector retention fixture", project="audit", embed=False,
                          description="Reviewed violet-wharf-952 evidence.")
    current = m.load_embed_cache()[edited]
    assert current["desc"] == "Reviewed violet-wharf-952 evidence."
    assert not current.get("vec"), "a changed input must not retain its old vector"
    assert model.call_count == 0
print("R4 vector retention and invalidation: passed")
