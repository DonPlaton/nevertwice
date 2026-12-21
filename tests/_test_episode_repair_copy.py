"""R1: source-verified repair publishes a new copy or publishes nothing."""
from __future__ import annotations

import copy
import hashlib
import json
import sys
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import _env_guard  # noqa: F401,E402
from _sandbox import make_sandbox  # noqa: E402
from nevertwice import episodic, episodic_store, memory_hook as m  # noqa: E402
from nevertwice import repair_evidence as repair  # noqa: E402

root = make_sandbox(m, prefix="nw_repair_", offline=True)
source = root / "source-copy"
source.mkdir()
m._rebase_vault(source)
stem = "episode-2026-10-01-repair-0"
original = "Alice: As a single parent I chose Eastwood Agency.\nBob: I chose Harbour Agency."
chunks = episodic.extract_episodic_chunks(original, session_date="2026-10-01")
assert len(chunks) == 1
clean = chunks[0]
bad = clean.replace("single parent", "single parent [relationship status: single]")
bad = bad.replace("I chose", "I (Alice; Bob has not chosen or considered this agency) chose", 1)
row = dict(ntype="pattern", project="audit", title="Repair fixture", desc=bad,
           prevention="", confidence=0.9, recurrence=3, vec=[1.0, 0.0], salience=0.2)
unchanged = {**row, "desc": "Unchanged evidence.", "title": "Unchanged fixture"}
m.save_embed_cache({stem: row, "unrelated-fixture": unchanged})
m.save_embed_meta({"model": "fixture-space", "prefixed": False})
transcript = root / "original.txt"
transcript.write_bytes(original.encode("utf-8"))
manifest = root / "sources.json"
binding = {"transcript": transcript.name, "sha256": hashlib.sha256(transcript.read_bytes()).hexdigest(),
           "date": "2026-10-01"}
manifest.write_text(json.dumps({"schema": 1, "episodes": {stem: binding}}), encoding="utf-8")


def tree(path):
    return {p.relative_to(path).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in path.rglob("*") if p.is_file()}


before = tree(source)
output = root / "repaired-copy"
with patch.object(m, "embed_text", side_effect=AssertionError("dry run embedded")), \
        patch.object(m, "generate_json", side_effect=AssertionError("repair called LLM")):
    report = repair.repair_copy(source, output, manifest, apply=False, engine=m)
assert report["repairs"] == 1 and not output.exists()
assert tree(source) == before, "dry run changed the source copy"

with patch.object(m, "embed_cache_usable", return_value=True), \
        patch.object(m, "embed_text", return_value=[0.0, 1.0]) as embed, \
        patch.object(m, "generate_json", side_effect=AssertionError("repair called LLM")):
    report = repair.repair_copy(source, output, manifest, apply=True, engine=m)
assert report["repairs"] == 1 and report["vectors_recomputed"] == 1
assert embed.call_count == 1, "only changed vector inputs need embedding"
assert tree(source) == before, "apply changed the original copy"
m._rebase_vault(output)
fixed = copy.deepcopy(m.load_embed_cache())
assert fixed[stem]["desc"] == clean and fixed[stem]["vec"] == [0.0, 1.0]
assert all(fixed[stem][key] == row[key] for key in ("confidence", "recurrence", "salience", "title", "project"))
assert fixed["unrelated-fixture"] == unchanged
assert episodic_store.load(output)[stem]["desc"] == clean
assert m._sibling("index_sqlite").build() == 2
assert not (output / ".git").exists(), "a worktree pointer or remote hooks must not be copied"
assert m.load_embed_meta() == {"model": "fixture-space", "prefixed": False}


def refused(label, dest, manifest_path=manifest):
    old = tree(source)
    prior_dest = tree(dest) if dest.exists() else None
    try:
        repair.repair_copy(source, dest, manifest_path, apply=True, engine=m)
    except (ValueError, OSError):
        pass
    else:
        raise AssertionError(label)
    assert tree(source) == old, label
    assert (tree(dest) if dest.exists() else None) == prior_dest, label


refused("existing output is not overwritten", output)
broken = root / "bad-sources.json"
broken.write_text(json.dumps({"schema": 1, "episodes": {stem: {**binding, "sha256": "0" * 64}}}), encoding="utf-8")
refused("wrong transcript hash must refuse", root / "bad-hash", broken)
broken.write_text(json.dumps({"schema": 1, "episodes": {}}), encoding="utf-8")
refused("missing source binding must refuse", root / "missing", broken)
with patch.object(m, "embed_cache_usable", return_value=True), patch.object(m, "embed_text", return_value=None):
    refused("unavailable embedding must not silently demote a valid vector", root / "no-embed")

# Literal marker text in the actual source is evidence, not a generated annotation.
literal = root / "literal.txt"
literal.write_bytes(b"Alice: As a single parent [relationship status: single] I keep this literal label.")
literal_clean = episodic.extract_episodic_chunks(literal.read_text(), session_date="2026-10-01")[0]
m._rebase_vault(source)
m.save_embed_cache({stem: {**row, "desc": literal_clean}})
literal_binding = {**binding, "transcript": literal.name, "sha256": hashlib.sha256(literal.read_bytes()).hexdigest()}
broken.write_text(json.dumps({"schema": 1, "episodes": {stem: literal_binding}}), encoding="utf-8")
with patch.object(m, "embed_text", side_effect=AssertionError("unchanged literal embedded")):
    result = repair.repair_copy(source, root / "literal-copy", broken, apply=True, engine=m)
assert result["repairs"] == 0
m._rebase_vault(root / "literal-copy")
assert m.load_embed_cache()[stem]["desc"] == literal_clean
print("R1 copy repair: dry run, exact source proof, vectors, metadata, refusal and literal evidence passed")
