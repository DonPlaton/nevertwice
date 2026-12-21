"""D2: source context survives cache publication, metadata refresh and cold copy.

Provider calls are counted at the actual embedding boundary. Provenance-only
refresh changes no embedding input and must reuse the already valid vector.
Full rebuild of a Markdown-only copy may embed each missing vector once.
"""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import _env_guard  # noqa: F401,E402
from _sandbox import make_sandbox  # noqa: E402
from nevertwice import embed_index, episodic_store as store, memory_hook as m  # noqa: E402

passed = failed = 0
real_cache_usable = m.embed_cache_usable


def check(label, condition, detail=""):
    global passed, failed
    print(("PASS " if condition else "FAIL ") + label
          + (f" [{detail}]" if not condition and detail else ""))
    passed += int(bool(condition))
    failed += int(not condition)


def set_context(path, frame):
    raw = path.read_bytes().decode("utf-8")
    header, body = raw.removeprefix("---\n").split("\n---\n", 1)
    meta = {k: json.loads(value) for k, value in
            (line.split(":", 1) for line in header.splitlines())}
    meta["entry"]["episode_context"] = frame
    path.write_text("---\n" + "\n".join(f"{k}: {json.dumps(v, ensure_ascii=False)}"
                    for k, v in meta.items()) + "\n---\n" + body, encoding="utf-8", newline="")


vault = make_sandbox(m, offline=True)
records = [(f"episode-2026-10-01-rebuild-{i}", "pattern", "audit", f"Context fixture {i}",
            f"[Date: 2026-10-01 | Speaker: user] Durable context marker amber-{i}.", "", 0.9)
           for i in range(2)]
saved = store.persist(vault, "rebuild-context", "audit", records, {})
canonical = store.load(vault)
check("capture supplies context for derived publication", all(
    isinstance(row[7].get("episode_context"), dict) for row in saved))
with patch.object(m, "embed_text", side_effect=AssertionError("text publication called embedding")):
    m.register_note_text(saved)
published = m.load_embed_cache()
check("text-only cache publication retains canonical context", all(
    isinstance(canonical[stem].get("episode_context"), dict)
    and published.get(stem, {}).get("episode_context") == canonical[stem]["episode_context"]
    for stem in canonical))

# Explicit frames let the index-refresh test exercise existing behavior rather
# than merely failing because the writer has not gained context metadata yet.
stems = [row[0] for row in saved]
for i, stem in enumerate(stems):
    set_context(vault / canonical[stem]["episode_source"], {
        "capture": "a" * 64, "position": i,
        "previous": stems[i - 1] if i else None,
        "next": stems[i + 1] if i + 1 < len(stems) else None,
    })
canonical = store.load(vault)
vectors = {stem: {**entry, "vec": [1.0, 0.0]} for stem, entry in canonical.items()}
for entry in vectors.values():
    entry.pop("episode_context")
m.save_embed_cache(vectors)
before = {p.name: p.read_bytes() for p in (vault / "Episodes").glob("*.md")}
with patch.object(m, "embed_text", return_value=[0.0, 1.0]) as embed, \
        patch.object(m, "embed_cache_usable", return_value=True):
    embed_index._run_embed(False)
updated = m.load_embed_cache()
check("metadata-only refresh performs zero embedding calls", embed.call_count == 0, str(embed.call_count))
check("metadata-only refresh retains original valid vectors",
      all(updated[stem].get("vec") == [1.0, 0.0] for stem in stems))
check("metadata-only refresh publishes canonical context metadata", all(
    updated[stem].get("episode_context") == canonical[stem]["episode_context"] for stem in stems))
check("index refresh leaves canonical evidence byte-identical",
      before == {p.name: p.read_bytes() for p in (vault / "Episodes").glob("*.md")})

# An unchanged incremental replay is already supported and remains a negative
# control for accidental re-embedding on every read/index refresh.
with patch.object(m, "embed_text", side_effect=AssertionError("unchanged refresh called embedding")), \
        patch.object(m, "embed_cache_usable", return_value=True):
    embed_index._run_embed(False)
check("unchanged incremental refresh retains the same metadata", all(
    m.load_embed_cache()[stem].get("episode_context") == canonical[stem]["episode_context"] for stem in stems))

# The PUBLIC entrypoint owns embedding-space validation and forces rebuild.
# This already-correct baseline behavior must stay green; calling its private
# worker directly with an invalid-space cache would violate that precondition.
m.save_embed_cache({stem: {**entry, "vec": [1.0, 0.0]} for stem, entry in canonical.items()})
m.save_embed_meta({"model": "fixture-foreign-embedding-provider:model", "prefixed": False})
check("foreign-space fixture actually fails the real compatibility check", real_cache_usable() is False)
with patch.object(m, "embed_text", return_value=[0.0, 1.0]) as embed, \
        patch.object(m, "embedder_available", return_value=True), \
        patch.object(m, "embed_cache_usable", real_cache_usable), \
        patch.object(sys, "argv", ["embed_index.py"]):
    embed_index.main()
check("public incremental entrypoint rebuilds a foreign embedding space", embed.call_count == 2, str(embed.call_count))
check("public rebuild replaces foreign vectors and stamps current embedding space",
      all(m.load_embed_cache()[stem].get("vec") == [0.0, 1.0] for stem in stems))
check("public rebuild restores compatibility using the real metadata check", real_cache_usable() is True)

# Simulate a Markdown/Git-only copy: the canonical frame must be sufficient to
# restore derived state without any special cache or session-manifest file.
copied = make_sandbox(m, offline=True)
for source in vault.rglob("*.md"):
    destination = copied / source.relative_to(vault)
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, destination)
with patch.object(m, "embed_text", return_value=[1.0, 0.0]) as embed:
    embed_index._run_embed(True)
restored = m.load_embed_cache()
check("cold Markdown-only rebuild embeds precisely the two missing episode vectors", embed.call_count == 2)
check("cold rebuild preserves every exact source field including context", all(
    stem in restored and all(restored[stem].get(key) == value for key, value in entry.items())
    for stem, entry in canonical.items()))
check("cold copy canonical bytes exactly match original source bytes",
      before == {p.name: p.read_bytes() for p in (copied / "Episodes").glob("*.md")})

print(f"Episode context rebuild: {passed} passed, {failed} failed")
raise SystemExit(bool(failed))
