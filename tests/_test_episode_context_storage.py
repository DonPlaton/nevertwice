"""D2: first-created source context is exact, immutable and retry-safe.

Context describes the order supplied in one persist batch, never stem arithmetic
or an inferred full-session timeline. Existing canonical bytes remain immutable
when later replay includes additional or reordered material.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import _env_guard  # noqa: F401,E402
from _sandbox import make_sandbox  # noqa: E402
from nevertwice import episodic_store as store, memory_hook as m, store_state  # noqa: E402

passed = failed = 0


def check(label, condition, detail=""):
    global passed, failed
    print(("PASS " if condition else "FAIL ") + label
          + (f" [{detail}]" if not condition and detail else ""))
    passed += int(bool(condition))
    failed += int(not condition)


def record(ordinal, text=None, project="audit"):
    stem = f"episode-2026-10-01-context-{ordinal}"
    desc = text or f"[Date: 2026-10-01 | Speaker: Morgan] Exact marker cedar-{ordinal}."
    return (stem, "pattern", project, f"Evidence marker {ordinal}", desc, "", 0.9)


def tree(vault):
    return {p.relative_to(vault).as_posix(): p.read_bytes()
            for p in (vault / "Episodes").glob("*.md")}


def source_header(path):
    raw = path.read_bytes().decode("utf-8")
    header = raw.split("\n---\n", 1)[0].removeprefix("---\n")
    return {k: json.loads(value) for k, value in
            (line.split(":", 1) for line in header.splitlines())}


def frames_are_exact(vault, rows, label):
    entries = store.load(vault)
    stems = [r[0] for r in rows]
    frames = [entries[s].get("episode_context") for s in stems]
    check(label + ": every first-created source has a context frame",
          all(isinstance(c, dict) for c in frames))
    check(label + ": capture identity is a shared opaque SHA-256 value",
          all(isinstance(c, dict) and re.fullmatch(r"[0-9a-f]{64}", c.get("capture", ""))
              for c in frames)
          and len({c.get("capture") for c in frames if isinstance(c, dict)}) == 1)
    check(label + ": exact input order and final canonical identities are recorded",
          all(isinstance(c, dict) and c.get("position") == i
              and c.get("previous") == (stems[i - 1] if i else None)
              and c.get("next") == (stems[i + 1] if i + 1 < len(stems) else None)
              for i, c in enumerate(frames)))
    check(label + ": context is published in rec[7] for derived indexes",
          all(isinstance(c, dict) and rows[i][7].get("episode_context") == c
              for i, c in enumerate(frames)))
    owners = [source_header(vault / entries[s]["episode_source"])["session"] for s in stems]
    check(label + ": canonical owner is shared and opaque",
          len(set(owners)) == 1 and bool(re.fullmatch(r"[0-9a-f]{32}", owners[0])))
    return entries


vault = make_sandbox(m, offline=True)
# Numerical suffixes deliberately disagree with capture order.
records = [record(8), record(2), record(15)]
with patch.object(m, "embed_text", side_effect=AssertionError("persist called embedding")), \
        patch.object(m, "generate_json", side_effect=AssertionError("persist called extraction")):
    saved = store.persist(vault, "private-context-session", "audit", records, {})
check("initial capture retains every identity and embedding input", [r[:7] for r in saved] == records)
entries = frames_are_exact(vault, saved, "initial capture")
original = tree(vault)
check("raw session identifier does not enter canonical files",
      all(b"private-context-session" not in raw for raw in original.values()))

retry = store.persist(vault, "private-context-session", "audit", records, entries)
check("identical retry retains canonical source bytes", tree(vault) == original)
check("identical retry retains record identity and context publication", retry == saved)

# A full replay can shift an existing passage's position and surrounding chunks.
# Only newly created sources receive the new frame; old sources are never updated.
grown = [record(101), *records, record(102)]
replayed = store.persist(vault, "private-context-session", "audit", grown, store.load(vault))
after = tree(vault)
check("full replay with growth preserves every existing canonical byte",
      all(after.get(path) == raw for path, raw in original.items()))
loaded = store.load(vault)
check("full replay adds both new exact evidence bodies", len(loaded) == len(entries) + 2
      and all(loaded[r[0]]["desc"] == r[4] for r in replayed))
check("existing context frames keep their original capture and positions",
      all(loaded[s].get("episode_context") == e.get("episode_context") for s, e in entries.items()))
new_frames = [loaded[r[0]].get("episode_context") for r in (replayed[0], replayed[-1])]
old_capture = entries[saved[0][0]].get("episode_context", {}).get("capture")
check("newly created sources have a distinct shared replay frame",
      all(isinstance(c, dict) and c.get("capture") != old_capture for c in new_frames)
      and new_frames[0].get("capture") == new_frames[1].get("capture"))

# A tail-only capture is not permission to invent a link to the old transcript.
before_tail = tree(vault)
tail = store.persist(vault, "private-context-session", "audit", [record(103)], store.load(vault))
tail_frame = store.load(vault)[tail[0][0]].get("episode_context", {})
check("tail capture is a separate singleton context boundary",
      tail_frame.get("position") == 0 and tail_frame.get("previous") is None
      and tail_frame.get("next") is None and tail_frame.get("capture") != old_capture)
check("tail capture also leaves all old sources byte-identical",
      all(tree(vault).get(path) == raw for path, raw in before_tail.items()))

# Cold derived indexes must not allow equal legacy suffixes to overwrite owners.
first_owner = source_header(vault / entries[saved[0][0]]["episode_source"])["session"]
collision_records = [record(8, "[Date: 2026-10-01 | Speaker: Riley] Different amber evidence."),
                     record(2, "[Date: 2026-10-01 | Speaker: Riley] Different silver evidence.")]
collision = store.persist(vault, "other-private-context-session", "audit", collision_records, {})
collision_entries = frames_are_exact(vault, collision, "cold identity collision")
check("cold collision allocates distinct final identities", not ({r[0] for r in collision} & set(entries)))
check("cold collision has a different canonical owner",
      source_header(vault / collision_entries[collision[0][0]]["episode_source"])["session"] != first_owner)
check("cold collision does not rewrite any original source",
      all(tree(vault).get(path) == raw for path, raw in original.items()))

vault = make_sandbox(m, offline=True)
same = "[Date: 2026-10-01 | Speaker: Morgan] The same statement happened twice."
repeated = [record(0, same), record(1, same)]
repeated_saved = store.persist(vault, "repeated-context", "audit", repeated, {})
frames_are_exact(vault, repeated_saved, "distinct equal chunks")
check("equal chunks within a batch retain two identities", len(store.load(vault)) == 2)

# A source failure is real failure, and the existing successfully published source
# remains immutable when retry completes the capture.
vault = make_sandbox(m, offline=True)
real_write = store_state.write_atomic
writes = []


def fail_second_source(path, *args, **kwargs):
    path = Path(path)
    if path.parent == vault / "Episodes" and path.suffix == ".md":
        writes.append(path)
        if len(writes) == 2:
            raise OSError("injected second context source failure")
    return real_write(path, *args, **kwargs)


caught = False
with patch.object(store_state, "write_atomic", side_effect=fail_second_source):
    try:
        store.persist(vault, "partial-context", "audit", records, {})
    except OSError:
        caught = True
partial = tree(vault)
check("partial context publication propagates source failure", caught)
check("fault injection actually publishes only the first source", len(partial) == 1)
recovered = store.persist(vault, "partial-context", "audit", records, {})
check("retry completes every source after partial publication", len(store.load(vault)) == 3)
check("retry never rewrites the first successfully published source",
      all(tree(vault).get(path) == raw for path, raw in partial.items()))
frames_are_exact(vault, recovered, "partial publication recovery")

print(f"Episode context storage: {passed} passed, {failed} failed")
raise SystemExit(bool(failed))
