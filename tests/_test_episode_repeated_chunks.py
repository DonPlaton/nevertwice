"""A retry is idempotent without collapsing distinct equal chunks in one batch."""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import _env_guard  # noqa: F401,E402
from _sandbox import make_sandbox  # noqa: E402
from nevertwice import episodic_store, memory_hook as m  # noqa: E402

vault = make_sandbox(m, offline=True)
desc = "[Date: 2026-10-01 | Speaker: user] The same utterance appeared twice."
records = [(f"episode-2026-10-01-repeat-{i}", "pattern", "audit", f"Episode repeat-{i}", desc, "", 0.9)
           for i in range(2)]
saved = episodic_store.persist(vault, "repeated-chunks", "audit", records, {})
assert [row[:7] for row in saved] == records, "initial persistence collapsed distinct repeated chunks"
first = {p.name: p.read_bytes() for p in (vault / "Episodes").glob("*.md")}
assert len(first) == 2
print("  ok   distinct equal chunks retain both original identities and embedding inputs")
retried = episodic_store.persist(vault, "repeated-chunks", "audit", records, episodic_store.load(vault))
assert [row[:7] for row in retried] == records, "retry changed repeated chunk identities or input order"
assert first == {p.name: p.read_bytes() for p in (vault / "Episodes").glob("*.md")}
print("  ok   retry preserves both identities, input order and unchanged source bytes")
print("\nRepeated episode chunks: 2 passed, 0 failed")
