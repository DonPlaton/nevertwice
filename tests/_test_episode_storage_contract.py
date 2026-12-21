"""Source authority, privacy, and model-call budget for durable episodes."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import _env_guard  # noqa: F401,E402
from _sandbox import make_sandbox  # noqa: E402
from nevertwice import embed_index, episodic_store, memory_hook as m  # noqa: E402

passed = failed = 0


def check(label, condition):
    global passed, failed
    print(("  ok   " if condition else "  FAIL ") + label)
    passed += int(bool(condition))
    failed += int(not condition)


vault = make_sandbox(m, offline=True)
legacy_stem = "episode-2025-01-02-legacy-0"
legacy = {"ntype": "pattern", "project": "audit", "title": "Existing episode",
          "desc": "[Date: 2025-01-02 | Speaker: user] Legacy fixture.",
          "prevention": "", "recurrence": 1, "confidence": 0.9, "vec": [1.0, 0.0]}
m.save_embed_cache({legacy_stem: legacy})
with patch.object(m, "embed_text", return_value=[1.0, 0.0]) as emb:
    embed_index._run_embed(False)
    check("incremental migration reuses an existing valid vector without a model call", emb.call_count == 0)
    entry = m.load_embed_cache()[legacy_stem]
    check("incremental migration records canonical provenance", bool(entry.get("episode_source")))
    calls = emb.call_count
    embed_index._run_embed(False)
    check("unchanged incremental index adds no model work", emb.call_count == calls)

# A source may contain delimiters and Windows line endings in its evidence. They
# are body bytes, not a second header, and must survive the storage round trip.
stem = "episode-2026-10-01-special-0"
desc = "[Date: 2026-10-01 | Speaker: user] Exact text.\r\n---\nname: quoted \"value\"\n"
records = [(stem, "pattern", "audit", "Exact source", desc, "", 0.9)]
saved = episodic_store.persist(vault, "../../not-a-path", "audit", records, m.load_embed_cache())
restored = episodic_store.load(vault)
check("body delimiters, CRLF and trailing newline round-trip exactly", restored[stem]["desc"] == desc)
check("source filenames stay inside Episodes", all(p.parent == vault / "Episodes" for p in (vault / "Episodes").glob("*.md")))
check("full session identity is hashed in source metadata", "../../not-a-path" not in (vault / saved[0][7]["episode_source"]).read_text(encoding="utf-8"))
bad = [("episode-../../escape-0", *records[0][1:])]
rejected = False
try:
    episodic_store.persist(vault, "bad", "audit", bad, {})
except ValueError:
    rejected = True
check("unsafe source identity is rejected before writing", rejected and not (vault / "escape-0.md").exists())

# Editing the canonical body changes the rebuilt evidence, never the cached copy
# back into the source. Preserve rank metadata and issue just one embedding call
# for the changed source on an incremental update.
source_path = vault / saved[0][7]["episode_source"]
new_desc = desc.replace("Exact text", "Reviewed text")
raw = source_path.read_bytes()
source_path.write_bytes(raw.replace(b"Exact text", b"Reviewed text"))
with patch.object(m, "embed_text", return_value=[0.0, 1.0]):
    embed_index._run_embed(True)
check("source edit is authoritative after rebuild", m.load_embed_cache()[stem]["desc"] == new_desc)

# The durable tier consumes only the already-redacted pipeline output and is
# absent in explicit code mode, as before.
vault = make_sandbox(m, offline=True)
extraction = {"project_relevant": True, "session_summary": "Fixture",
              "patterns": [], "mistakes": [], "decisions": []}
secret = "sk-" + "b" * 40
for mode in ("code", "all"):
    with patch.dict(os.environ, {"NEVERTWICE_EXTRACT_MODE": mode}), \
            patch.object(m, "generate_json", return_value=extraction), \
            patch.object(m, "embed_text", return_value=[1.0, 0.0]):
        m.process_session("privacy-" + mode, str(HERE.parent), "", "ingest", {},
                          transcript_text=f"user: Fixture key {secret}.", project_override="audit",
                          timestamp="2026-10-01")
    sources = list((vault / "Episodes").glob("*.md"))
    if mode == "code":
        check("code capture creates no episodic source", not sources)
    else:
        check("all-domain source contains redacted evidence only",
              bool(sources) and all(secret not in p.read_text(encoding="utf-8") for p in sources))
        check("cache also contains no original secret", secret not in json.dumps(m.load_embed_cache()))

print(f"\nEpisode storage contract: {passed} passed, {failed} failed")
raise SystemExit(bool(failed))
