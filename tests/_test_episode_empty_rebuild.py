"""Deleting the last canonical episode must produce a truly empty index."""
from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import _env_guard  # noqa: F401,E402
from _sandbox import make_sandbox  # noqa: E402
from nevertwice import embed_index, episodic_store, memory_hook as m  # noqa: E402

for rebuild in (True, False):
    vault = make_sandbox(m, offline=True)
    recs = [("episode-2026-10-01-last-0", "pattern", "audit", "Last episode",
             "[Date: 2026-10-01 | Speaker: user] Remove this evidence.", "", 0.9)]
    saved = episodic_store.persist(vault, "last-session", "audit", recs, {})
    with patch.object(m, "embed_text", return_value=[1.0, 0.0]):
        m.update_embeddings(saved)
        assert len(m.load_embed_cache()) == 1
        for source in (vault / "Episodes").glob("*.md"):
            source.unlink()
        embed_index._run_embed(rebuild)
    # Forget in-process state: a new process must see the same committed deletion.
    m._rebase_vault(vault)
    assert m.load_embed_cache() == {}, (rebuild, m.load_embed_cache())
    assert episodic_store.load(vault) == {}
    print(f"  ok   deleting the last episode stays deleted (rebuild={rebuild})")

print("\nEmpty episode index: 2 passed, 0 failed")
