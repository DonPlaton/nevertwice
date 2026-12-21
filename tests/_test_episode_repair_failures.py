"""R1 repair fails closed on ambiguous evidence, changed sources and index failure."""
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
from nevertwice import episodic, episodic_store, memory_hook as m, repair_evidence as repair  # noqa: E402

root = make_sandbox(m, offline=True)
source = root / "source"
source.mkdir()
m._rebase_vault(source)
stem = "episode-2026-10-01-failed-0"
text = "Alice: As a single parent I chose Eastwood Agency."
clean = episodic.extract_episodic_chunks(text, session_date="2026-10-01")[0]
bad = clean.replace("single parent", "single parent [relationship status: single]")
record = (stem, "pattern", "audit", "Canonical repair fixture", bad, "", 0.9)
saved = episodic_store.persist(source, "source-session", "audit", [record], {})
row = {**episodic_store.load(source)[stem], "vec": [1.0, 0.0]}
m.save_embed_cache({stem: row})
m.save_embed_meta({"model": "fixture-space", "prefixed": False})
original = root / "original.txt"
original.write_bytes(text.encode())
manifest = root / "manifest.json"
binding = {"transcript": original.name, "sha256": hashlib.sha256(original.read_bytes()).hexdigest(), "date": "2026-10-01"}


def bind(value):
    manifest.write_text(json.dumps({"schema": 1, "episodes": {stem: value}}), encoding="utf-8")


def snapshot(path):
    return {str(p.relative_to(path)): p.read_bytes() for p in path.rglob("*") if p.is_file()}


def refuse(label, **patches):
    output = root / label
    before = snapshot(source)
    with patch.object(m, "embed_cache_usable", return_value=True), \
            patch.object(m, "embed_text", **patches) as model:
        try:
            repair.repair_copy(source, output, manifest, apply=True, engine=m)
        except (ValueError, OSError):
            pass
        else:
            raise AssertionError(label)
    assert not output.exists(), label
    assert snapshot(source) == before, label
    return model.call_count


bind(binding)
assert refuse("wrong-dimension", return_value=[1.0]) == 1
assert refuse("nan-vector", return_value=[float("nan"), 0.0]) == 1
with patch.object(m, "embed_cache_usable", return_value=False):
    try:
        repair.repair_copy(source, root / "wrong-space", manifest, apply=True, engine=m)
    except ValueError:
        pass
    else:
        raise AssertionError("foreign embedding space accepted")
assert not (root / "wrong-space").exists()

bind({**binding, "sha256": hashlib.sha256(b"different source").hexdigest()})
assert refuse("mismatched-input", side_effect=AssertionError("invalid source embedded")) == 0
bind(binding)
with patch.object(repair, "_PROTECTED", (root,)):
    assert refuse("protected-source", side_effect=AssertionError("protected source embedded")) == 0

# An allowed copy cannot use a transcript from an excluded location either.
with patch.object(repair, "_PROTECTED", (original,)):
    assert refuse("protected-transcript", side_effect=AssertionError("protected transcript was read")) == 0

index = m._sibling("index_sqlite")
with patch.object(index, "build", side_effect=OSError("fixture index write failure")):
    assert refuse("index-failed", return_value=[0.0, 1.0]) == 1

# A literal input change during computation invalidates the source proof.
def changed_source(*args, **kwargs):
    original.write_bytes((text + " Changed.").encode())
    return [0.0, 1.0]

assert refuse("transcript-changed", side_effect=changed_source) == 1
print("R1 failure boundaries: dimensions, space, source hashes, protected paths and publication passed")
