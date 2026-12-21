"""Deterministic metadata ordering and idempotent publish for source fragments."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import _env_guard  # noqa: F401,E402
from _sandbox import make_sandbox  # noqa: E402
from nevertwice import episodic_store, memory_hook as m  # noqa: E402

passed = failed = 0


def check(label: str, condition: bool) -> None:
    global passed, failed
    print(("  ok   " if condition else "  FAIL ") + label)
    passed += int(bool(condition))
    failed += int(not condition)


vault = make_sandbox(m, offline=True)
frag = {
    "role": "user",
    "timestamp": "2026-12-21T10:00:00Z",
    "block_index": 0,
    "part_index": 0,
    "tool_use_id": None,
    "is_error": None,
    "text": "Keep deterministic metadata keys and avoid rewriting identical fragments.",
}

check("INITIAL_EPISODE_ATTRIBUTES constant is exposed",
      hasattr(episodic_store, "INITIAL_EPISODE_ATTRIBUTES")
      and episodic_store.INITIAL_EPISODE_ATTRIBUTES.endswith("*.md -text\n"))

saved = episodic_store.persist_source_fragments(vault, "sid-det-1", "proj", [frag])
check("first publish returns one fragment", len(saved) == 1)
rel = saved[0][7]["episode_source"]
frag_path = vault / rel
attrs_path = vault / "Episodes" / ".gitattributes"
check("fragment file and .gitattributes created", frag_path.is_file() and attrs_path.is_file())

# Verify sorted keys in stored source_fragment JSON metadata
meta = saved[0][7]["source_fragment"]
expected_keys = sorted(episodic_store._FRAGMENT_FIELDS)
check("returned source_fragment keys are sorted", list(meta.keys()) == expected_keys)
raw_lines = frag_path.read_text(encoding="utf-8").splitlines()
entry_line = next(ln for ln in raw_lines if ln.startswith("entry:"))
entry_obj = json.loads(entry_line.split(":", 1)[1])
check("on-disk frontmatter source_fragment keys are sorted",
      list(entry_obj["source_fragment"].keys()) == expected_keys)

# Verify idempotent retry does NOT rewrite an already-published identical fragment,
# yet still restores missing .gitattributes.
old_mtime_ns = frag_path.stat().st_mtime_ns
old_bytes = frag_path.read_bytes()
attrs_path.unlink()
time.sleep(0.02)
saved_again = episodic_store.persist_source_fragments(vault, "sid-det-1", "proj", [frag])
check("retry restores missing .gitattributes", attrs_path.is_file()
      and attrs_path.read_text(encoding="utf-8").splitlines()[-1] == "*.md -text")
check("retry preserves fragment bytes and skips unnecessary rewrite (mtime unchanged)",
      frag_path.read_bytes() == old_bytes and frag_path.stat().st_mtime_ns == old_mtime_ns)
check("retry returns identical metadata", saved_again[0][7]["source_fragment"] == meta)

# Verify an existing valid fragment with a different JSON key ordering in frontmatter
# is NOT rewritten on retry (published validated source stays untouched).
unsorted_meta = {k: meta[k] for k in reversed(expected_keys)}
entry_obj_unsorted = {**entry_obj, "source_fragment": unsorted_meta}
body = frag_path.read_text(encoding="utf-8").split("\n---\n", 1)[1]
# Reconstruct exact frontmatter + body cleanly
hdr_lines = frag_path.read_text(encoding="utf-8").split("\n---\n", 1)[0].splitlines()
rebuilt_hdr = []
for ln in hdr_lines:
    if ln.startswith("entry:"):
        rebuilt_hdr.append("entry: " + json.dumps(entry_obj_unsorted, ensure_ascii=False, allow_nan=False))
    else:
        rebuilt_hdr.append(ln)
wire_text = "\n".join(rebuilt_hdr) + "\n---\n" + body
frag_path.write_bytes(wire_text.encode("utf-8"))
alt_bytes = frag_path.read_bytes()
alt_mtime_ns = frag_path.stat().st_mtime_ns
time.sleep(0.02)
episodic_store.persist_source_fragments(vault, "sid-det-1", "proj", [frag])
check("retry does not reserialize a validated existing fragment with different key order",
      frag_path.read_bytes() == alt_bytes and frag_path.stat().st_mtime_ns == alt_mtime_ns)

# Verify custom rules in .gitattributes are preserved and rule appended if missing
attrs_path.write_text("*.txt text\n", encoding="utf-8")
episodic_store.persist_source_fragments(vault, "sid-det-1", "proj", [frag])
check("existing custom .gitattributes rule preserved with *.md -text appended",
      attrs_path.read_text(encoding="utf-8") == "*.txt text\n*.md -text\n")

# F3: tool fragment with artifact + session_note must sort ALL metadata keys alphabetically
tool_frag = {
    "role": "tool",
    "timestamp": "2026-12-21T10:01:00Z",
    "block_index": 1,
    "part_index": 0,
    "tool_use_id": "call_1",
    "is_error": False,
    "artifact": "src/a.py",
    "text": "Read ok.",
}
saved_tool = episodic_store.persist_source_fragments(
    vault, "sid-det-2", "proj", [tool_frag], session_note="sess-1")
tool_meta = saved_tool[0][7]["source_fragment"]
check("F3: returned source_fragment keys including artifact and session_note are sorted",
      list(tool_meta.keys()) == sorted(tool_meta.keys()))
tool_path = vault / saved_tool[0][7]["episode_source"]
tool_entry_line = next(ln for ln in tool_path.read_text(encoding="utf-8").splitlines()
                       if ln.startswith("entry:"))
tool_entry_obj = json.loads(tool_entry_line.split(":", 1)[1])
check("F3: on-disk source_fragment keys including artifact and session_note are sorted",
      list(tool_entry_obj["source_fragment"].keys()) == sorted(tool_entry_obj["source_fragment"].keys()))

# F1: Unicode line separators (U+2028, U+2029, U+0085) in JSON frontmatter must not split lines
uni_title = "line\u2028sep\u2029nel\x85end"
uni_stem = "episode-2026-12-21-unisep-0"
uni_rec = [(uni_stem, "pattern", "proj", uni_title, "Body text.", "", 0.9)]
saved_uni = episodic_store.persist(vault, "sid-uni-1", "proj", uni_rec, {})
uni_ok = False
try:
    loaded = episodic_store.load(vault)
    found_uni = episodic_store.find(vault, uni_stem)
    uni_ok = (loaded[uni_stem]["title"] == uni_title
              and found_uni is not None and found_uni["title"] == uni_title)
except ValueError as exc:
    print(f"       (F1 error: {exc})")
check("F1: episode title with U+2028, U+2029, and U+0085 round-trips via load() and find()",
      uni_ok)

# F1 on source_fragment.artifact as well (non-printable? U+2028 fails isprintable; test session_note!)
uni_note_frag = {
    "role": "user",
    "timestamp": "2026-12-21T10:02:00Z",
    "block_index": 2,
    "part_index": 0,
    "tool_use_id": None,
    "is_error": None,
    "text": "User note with unicode separator.",
}
saved_uni_frag = episodic_store.persist_source_fragments(
    vault, "sid-uni-2", "proj", [uni_note_frag], session_note="note\u2028sep\u2029nel\x85x")
uni_frag_stem = saved_uni_frag[0][0]
found_frag = episodic_store.find_source_fragment(vault, uni_frag_stem, "proj")
check("F1: source_fragment with U+2028/U+2029/U+0085 in session_note round-trips via find_source_fragment()",
      found_frag is not None and found_frag["source_fragment"]["session_note"] == "note\u2028sep\u2029nel\x85x")

print(f"{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
