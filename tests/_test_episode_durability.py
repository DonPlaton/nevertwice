"""Episode evidence is Markdown-owned; indexes may be discarded and rebuilt.

Only extraction and embedding HTTP boundaries are substituted. All captures,
atomic source writes, cache journals, rebuilds and search formatting are real.
Every store is disposable. No installed or conserved memory is inspected.
"""
from __future__ import annotations

import copy
import json
import os
import shutil
import sys
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(HERE), str(ROOT)]
import _env_guard  # noqa: F401,E402
from _sandbox import make_sandbox  # noqa: E402
from nevertwice import embed_index, memory_hook as m, memory_search as search  # noqa: E402
from nevertwice import store_state  # noqa: E402

passed = failed = 0
MARKER = "cedar-orchid-57463"
DAY = "2026-10-01"
EXTRACTION = {
    "project_relevant": True, "session_summary": "A short fixture session.",
    "patterns": [{"title": "Atomic state updates",
                  "description": "Persist complete records with the existing writer."}],
    "mistakes": [], "decisions": [], "context_update": "",
}
RANK_FIELDS = ("ntype", "project", "title", "desc", "prevention", "confidence", "recurrence")


def check(label, condition, detail=""):
    global passed, failed
    print(("  ok   " if condition else "  FAIL ") + label
          + (f" [{detail}]" if not condition else ""))
    passed += int(bool(condition))
    failed += int(not condition)


def episodes(cache=None):
    return {s: r for s, r in (m.load_embed_cache() if cache is None else cache).items()
            if s.startswith("episode-")}


def capture(sid="episode-case", text=None, project="audit", db=None, path=""):
    db = {} if db is None else db
    return m.process_session(sid, str(ROOT), path, "ingest", db,
                             transcript_text=text, project_override=project, timestamp=DAY)


def recall(cache):
    with patch.object(search.m, "load_embed_cache", return_value=cache), \
            patch.object(search.m, "embedder_available", return_value=False):
        rows, _ = search.search_core(MARKER, "audit", k=10, rerank=False, xrerank=False)
    return [(r["stem"], r["description"], r["score"]) for r in rows]


def phase(label, fn):
    try:
        fn()
    except (Exception, SystemExit) as exc:
        check(label, False, f"{type(exc).__name__}: {exc}")


def round_trip():
    vault = make_sandbox(m, offline=True)
    db = {}
    text = f"user: The fixture marker is {MARKER}."
    with patch.object(m, "generate_json", return_value=copy.deepcopy(EXTRACTION)) as llm, \
            patch.object(m, "embed_text", return_value=[1.0, 0.0]) as emb, \
            patch.object(m, "embed_cache_usable", return_value=True):
        check("capture succeeds", capture(text=text, db=db))
        before = m.load_embed_cache()
        eps = episodes(before)
        check("fixture has one user episode", len(eps) == 1)
        check("ordinary capture keeps one extraction call", llm.call_count == 1, llm.call_count)
        # The existing pipeline embeds the typed-note dedup query as well as the
        # two output records. Persistence must add no call to this baseline.
        check("ordinary capture keeps its existing three embedding calls", emb.call_count == 3,
              emb.call_count)
        stem = f"episode-{DAY}-e-case-0"
        expected = f"[Date: {DAY} | Speaker: user] The fixture marker is {MARKER}."
        check("ordinary capture preserves episode identity and verbatim evidence",
              stem in eps and eps[stem]["desc"] == expected, eps)
        check("ordinary capture preserves embedding input",
              any(c.args == (f"Episode {DAY} e-case-0\n{expected}",)
                  for c in emb.call_args_list))
        sources = list((vault / "Episodes").glob("*.md"))
        check("episode omitted from summary has a canonical Markdown source", bool(sources))
        check("canonical body equals redacted retrieval evidence byte for byte",
              bool(sources) and sources[0].read_bytes().split(b"\n---\n", 1)[-1]
              == expected.encode())
        prior_files = {p.name: p.read_bytes() for p in sources}
        prior_calls = (llm.call_count, emb.call_count)
        check("same processed session is skipped", not capture(text=text, db=db))
        check("repeat import creates no sources or model work",
              prior_files == {p.name: p.read_bytes() for p in (vault / "Episodes").glob("*.md")}
              and prior_calls == (llm.call_count, emb.call_count))
        check("retry without processed watermark reuses canonical identities", capture(text=text))
        check("crash retry keeps one source per episode",
              prior_files == {p.name: p.read_bytes() for p in (vault / "Episodes").glob("*.md")})
        before = m.load_embed_cache()
        expected_recall = recall(before)
        check("baseline evidence reaches real lexical recall", any(MARKER in r[1] for r in expected_recall))
        embed_index._run_embed(True)
        after = m.load_embed_cache()
        check("successful rebuild retains every episode", set(episodes(before)) <= set(after))
        check("rebuild preserves all episode ranking fields",
              all(s in after and all(r.get(k) == after[s].get(k) for k in RANK_FIELDS)
                  for s, r in episodes(before).items()))
        check("rebuild preserves lexical order, scores and context text", recall(after) == expected_recall)
        # Simulate a Markdown/Git-only checkout: no caches, journal, metadata or SQLite.
        cold = make_sandbox(m, offline=True)
        for source in vault.rglob("*.md"):
            dest = cold / source.relative_to(vault)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, dest)
        with patch.object(m, "embed_text", return_value=[1.0, 0.0]):
            embed_index._run_embed(True)
        restored = m.load_embed_cache()
        check("Markdown alone restores the episode set", set(episodes(restored)) == set(eps))
        check("Markdown alone restores exact role, date, confidence and text",
              all(s in restored and all(r.get(k) == restored[s].get(k) for k in RANK_FIELDS)
                  for s, r in eps.items()))
        check("Markdown-only restoration preserves lexical recall", recall(restored) == expected_recall)


def growth_and_collisions():
    vault = make_sandbox(m, offline=True)
    transcript = vault / "transcripts" / "growth.jsonl"
    db = {}

    def append(text):
        event = {"type": "user", "timestamp": f"{DAY}T12:00:00Z", "cwd": str(ROOT),
                 "message": {"role": "user", "content": text}}
        with transcript.open("a", encoding="utf-8", newline="") as f:
            f.write(json.dumps(event) + "\n")

    with patch.object(m, "generate_json", side_effect=lambda *a, **k: copy.deepcopy(EXTRACTION)), \
            patch.object(m, "embed_text", return_value=[1.0, 0.0]), \
            patch.object(m, "embed_cache_usable", return_value=True):
        append("First durable marker: amber-owl-731.")
        check("file session capture succeeds", capture("grow-case", db=db, path=str(transcript)))
        first = episodes()
        append("Second durable marker: silver-lynx-629.")
        check("growing session is captured", capture("grow-case", db=db, path=str(transcript)))
        growing = episodes()
        check("growing session retains old text and adds tail",
              len(growing) == len(first) + 1
              and any("amber-owl-731" in r["desc"] for r in growing.values())
              and any("silver-lynx-629" in r["desc"] for r in growing.values()))
        # Both IDs have the same legacy last-six-character identity.
        capture("other-grow-case", text="user: Third marker: violet-bear-928.")
        capture("grow-case", text="user: Fourth marker: coral-wren-462.", project="other")
        rows = episodes()
        check("same-tail sessions and distinct projects cannot overwrite evidence",
              len(rows) == len(growing) + 2
              and all(any(mark in r["desc"] for r in rows.values())
                      for mark in ("amber-owl-731", "silver-lynx-629", "violet-bear-928", "coral-wren-462")))
        check("every independently owned episode has a durable source",
              len(list((vault / "Episodes").glob("*.md"))) == len(rows))


def failures_and_legacy():
    vault = make_sandbox(m, offline=True)
    with patch.object(m, "generate_json", side_effect=lambda *a, **k: copy.deepcopy(EXTRACTION)), \
            patch.object(m, "embed_text", return_value=[1.0, 0.0]), \
            patch.object(m, "embed_cache_usable", return_value=True):
        capture(text=f"user: {MARKER}.")
        old = m.load_embed_cache()
        # A legacy episode has no canonical provenance. Preserve its existing historical
        # text as-is; migrating it must not certify or rewrite previous annotations.
        legacy = {"ntype": "pattern", "project": "audit", "title": "Legacy evidence",
                  "desc": "[Date: 2025-02-03 | Speaker: user] Original legacy marker.",
                  "prevention": "", "confidence": 0.9, "recurrence": 3, "resolved": True,
                  "vec": [1.0, 0.0]}
        m.save_embed_cache({**old, "episode-2025-02-03-legacy-0": legacy})
        embed_index._run_embed(True)
        after = m.load_embed_cache()
        check("legacy cache-only episode survives rebuild", after.get("episode-2025-02-03-legacy-0", {}).get("desc") == legacy["desc"])
        check("legacy ranking metadata survives migration",
              all(after.get("episode-2025-02-03-legacy-0", {}).get(k) == legacy[k]
                  for k in (*RANK_FIELDS, "resolved")))
        check("legacy evidence is exported to Markdown before cache replacement",
              any(legacy["desc"] in p.read_text(encoding="utf-8")
                  for p in (vault / "Episodes").glob("*.md")))
        # Deleting canonical evidence must not cause the stale cache to resurrect it.
        sources = list((vault / "Episodes").glob("*.md"))
        for p in sources:
            if MARKER in p.read_text(encoding="utf-8"):
                p.unlink()
        embed_index._run_embed(True)
        check("deliberate source deletion stays deleted",
              not any(MARKER in r["desc"] for r in episodes().values()))
        old = m.load_embed_cache()
        bad = vault / "Episodes" / "malformed.md"
        bad.parent.mkdir(parents=True, exist_ok=True)
        bad.write_text("---\nschema: 999\n---\nDo not silently drop me.", encoding="utf-8")
        rejected = False
        try:
            embed_index._run_embed(True)
        except (ValueError, OSError, SystemExit):
            rejected = True
        check("malformed canonical input rejects rebuild", rejected)
        check("malformed source leaves old cache generation intact", m.load_embed_cache() == old)
        bad.unlink()
        failed_embed = False
        with patch.object(m, "embed_text", return_value=None):
            try:
                embed_index._run_embed(True)
            except SystemExit as exc:
                failed_embed = exc.code == 3
        check("failed embedding rejects rebuild with existing failure policy", failed_embed)
        check("failed embedding leaves old cache generation intact", m.load_embed_cache() == old)


def atomic_failure_and_roles():
    vault = make_sandbox(m, offline=True)
    db = {}
    real_write = store_state.write_atomic

    def fail_source(path, *a, **kw):
        if "Episodes" in Path(path).parts:
            raise OSError("injected durable episode write failure")
        return real_write(path, *a, **kw)

    with patch.object(m, "generate_json", side_effect=lambda *a, **k: copy.deepcopy(EXTRACTION)), \
            patch.object(m, "embed_text", return_value=[1.0, 0.0]), \
            patch.object(m, "embed_cache_usable", return_value=True):
        caught = False
        with patch.object(store_state, "write_atomic", side_effect=fail_source):
            try:
                ok = capture(text=f"user: {MARKER}.", db=db)
                caught = ok is False
            except OSError:
                caught = True
        check("source write failure is visible to the caller", caught)
        check("source failure does not acknowledge processed session", "episode-case" not in db)
        check("failed source is not published to episodic cache", not episodes())
        check("source failure can be retried", capture(text=f"user: {MARKER}.", db=db))
        check("retry durably captures the evidence", bool(list((vault / "Episodes").glob("*.md"))))
        capture("role-case", text="assistant: Try the hypothetical rose-heron plan.\nuser: I chose the oak-finch plan.")
        roles = episodes()
        asst = {s: r for s, r in roles.items() if "rose-heron" in r["desc"]}
        user = {s: r for s, r in roles.items() if "oak-finch" in r["desc"]}
        check("assistant evidence retains its hypothetical label and low confidence",
              len(asst) == 1 and all(r["confidence"] == 0.55 and "NOT a confirmed user fact" in r["desc"] for r in asst.values()))
        check("user evidence retains its role and confidence",
              bool(user) and all(r["confidence"] == 0.9 and "Speaker: user" in r["desc"] for r in user.values()))
        embed_index._run_embed(True)
        restored = episodes()
        check("role and confidence survive the durable round trip",
              all(s in restored and all(restored[s].get(k) == r.get(k) for k in RANK_FIELDS)
                  for s, r in {**asst, **user}.items()))


with patch.dict(os.environ, {"NEVERTWICE_EXTRACT_MODE": "all", "NEVERTWICE_EPISODIC_INDEX": "1"}):
    for fn in (round_trip, growth_and_collisions, failures_and_legacy, atomic_failure_and_roles):
        phase(fn.__name__, fn)

print(f"\nEpisode durability: {passed} passed, {failed} failed")
raise SystemExit(bool(failed))
