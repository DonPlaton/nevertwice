"""Markdown identities remain authoritative when the disposable cache is absent/wrong."""
from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import _env_guard  # noqa: F401,E402
from _sandbox import make_sandbox  # noqa: E402
from nevertwice import embed_index, episodic_store, memory_hook as m  # noqa: E402

for variant in ("no-cache", "wrong-cache", "renamed-source"):
    vault = make_sandbox(m, offline=True)
    stem = "episode-2026-10-01-shared-0"
    first = (stem, "pattern", "first", "First source", "[Date: 2026-10-01 | Speaker: user] Amber source.", "", 0.9)
    second = (stem, "pattern", "second", "Second source", "[Date: 2026-10-01 | Speaker: user] Violet source.", "", 0.9)
    saved = episodic_store.persist(vault, "first-shared", "first", [first], {})
    if variant == "renamed-source":
        source = vault / saved[0][7]["episode_source"]
        source.rename(vault / "Episodes" / "readable-name.md")
    # A Markdown/Git-only clone has no cache. An outdated cache can even claim the
    # incoming entry already owns the identity: the actual source must still win.
    occupied = {} if variant != "wrong-cache" else {stem: dict(
        ntype=second[1], project=second[2], title=second[3], desc=second[4],
        prevention="", confidence=0.9, recurrence=1)}
    later = episodic_store.persist(vault, "second-shared", "second", [second], occupied)
    assert later[0][0] != stem, f"{variant}: reused an identity owned by another canonical source"
    restored = episodic_store.load(vault)
    assert len(restored) == 2 and restored[stem]["desc"] == first[4]
    assert restored[later[0][0]]["desc"] == second[4]
    with patch.object(m, "embed_text", return_value=[1.0, 0.0]):
        embed_index._run_embed(True)
    assert set(restored) <= set(m.load_embed_cache())
    print(f"  ok   {variant}: canonical identity wins and both sources rebuild")

print("\nCold episode identities: 3 passed, 0 failed")
