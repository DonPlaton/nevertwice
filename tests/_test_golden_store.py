#!/usr/bin/env python3
"""The same sessions in, the same bytes out - and the proof is checked against a canary.

Level 1 of the three-level proof that a refactor changed nothing. It drives the engine over a
fixed corpus with a deterministic extractor and a deterministic embedder (see `_golden_store.py`
for why they are *replaced* rather than switched off), then snapshots every note, its frontmatter,
the index and the order of a fixed set of queries.

The corpus is chosen to enter the code the project's headline numbers come from, because the
obvious corpus does not: a plain stubbed ingest enters 54% of the engine's statements and none of
`as_of`, `_same_fact_verdict`, `_replacement_guard`, `supersede_note`, `_same_replacement`,
`_mark_contested` or `_earlier_text`. So the corpus carries a supersession pair, a same-slug
contested pair sent through the sleep-time judge, an as-of question spanning both, a fired guard,
and recall over both live and retired notes.

Two invariants, and the second is what makes the first worth anything:

* **stable** - running the corpus twice gives the identical snapshot;
* **sensitive** - the canary: a `raise` injected into any of four load-bearing functions must make
  this proof FAIL. A proof those four can survive is empty, and would certify a refactor that broke
  them. `--canary` runs that check; the suite runs it as its last section. A raise only proves the
  proof ENTERED a function, so a fifth canary moves a number instead: see NUDGE below for what
  that measures and what it does not.

    python tests/_test_golden_store.py
    python tests/_test_golden_store.py --coverage    # print what the corpus enters
"""
from __future__ import annotations

from hashlib import sha256
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "nevertwice"))

import _env_guard  # noqa: F401,E402  hermetic: scrub store env before the engine bakes its paths
import memory_hook as m  # noqa: E402

import _golden_store as G  # noqa: E402
from _sandbox import make_sandbox  # noqa: E402

# This fixture verifies coding behavior; auto has separate transport/domain tests.
os.environ["NEVERTWICE_EXTRACT_MODE"] = "code"

P = F = 0
PROJ_DIR = str(Path(tempfile.gettempdir()) / "golden_proj")


def check(name, cond, detail=""):
    global P, F
    if cond:
        P += 1
        print(f"  [OK ] {name}")
    else:
        F += 1
        print(f"  [FAIL] {name}{chr(10) + detail if detail else ''}")


# ── the corpus ──────────────────────────────────────────────────────────────────────
#: Five sessions. Two of them state the same fact differently on different days, which is the
#: whole displacement machinery; one resolves a mistake; one is off-topic; one carries a literal
#: the guards can fire on.
#: Two of them exist so a query has an ORDER to lose. A corpus where every query returns one
#: or two candidates cannot be used to measure ranking: the only mutation it can see is a
#: forced flip of a pair. These two share vocabulary with the database question without
#: answering it, so "which database does the service use" fuses three candidates with distinct
#: scores, and the gap between rank 1 and rank 2 is a number that can be bisected.
TABLE = {
    "GS-CACHE": {
        "project_relevant": True,
        "decisions": [{"title": "the cache layer",
                       "description": "Redis 7 caches the service session data in production.",
                       "facts": ["Redis 7"]}],
        "patterns": [], "mistakes": [],
        "session_summary": "added a cache", "context_update": "cache added",
    },
    "GS-MIGRATION": {
        "project_relevant": True,
        "decisions": [{"title": "database migrations run with alembic",
                       "description": "Schema migrations for the production database run through Alembic.",
                       "facts": ["Alembic"]}],
        "patterns": [], "mistakes": [],
        "session_summary": "wired migrations", "context_update": "migrations wired",
    },
    "GS-DB-OLD": {
        "project_relevant": True,
        "decisions": [{"title": "production database version",
                       "description": "The service runs on Postgres 15 in production.",
                       "facts": ["Postgres 15"]}],
        "patterns": [], "mistakes": [],
        "session_summary": "picked the database", "context_update": "database chosen",
    },
    "GS-DB-NEW": {
        "project_relevant": True,
        "decisions": [{"title": "production database version",
                       "description": "The service runs on Postgres 16 in production.",
                       "facts": ["Postgres 16"]}],
        "patterns": [], "mistakes": [],
        "session_summary": "upgraded the database", "context_update": "database upgraded",
    },
    "GS-PORT": {
        "project_relevant": True,
        "decisions": [{"title": "the api listens on 8080",
                       "description": "The public API listens on port 8080.",
                       "facts": ["8080"]}],
        "patterns": [], "mistakes": [],
        "session_summary": "fixed the port", "context_update": "port settled",
    },
    "GS-BUG": {
        "project_relevant": True,
        "mistakes": [{"title": "eval on user input crashes the handler",
                      "description": "Calling eval on request data raised and took the worker down.",
                      "prevention": "Parse with json.loads instead of eval."}],
        "patterns": [], "decisions": [],
        "session_summary": "debugged the handler", "context_update": "handler fixed",
    },
    "GS-OFFTOPIC": {
        "project_relevant": False,
        "patterns": [{"title": "unrelated tinkering", "description": "Not about this project."}],
        "mistakes": [], "decisions": [],
        "session_summary": "off topic", "context_update": "",
    },
}


def judge(prompt: str) -> str:
    """The verdict the model would give, in the judge's own schema.

    It answers the PROMPT, so the engine's `_same_fact_verdict` builds that prompt and parses this
    answer for real, and `consolidate_memory` then applies its three replacement guards to the
    result. Replacing `_same_fact_verdict` itself would be easier and would leave all of that cold
    - which is exactly what the first draft of this suite did, silently.
    """
    return "replaces" if "postgres" in prompt.lower() else "separate"


def run_corpus(store: Path) -> dict:
    """Ingest the corpus, adjudicate, then ask the questions. Returns the snapshot."""
    G.install(m, TABLE, judge=judge)
    Path(PROJ_DIR).mkdir(parents=True, exist_ok=True)
    m.PROJECT_ROOTS = [str(Path(PROJ_DIR).parent)]
    m._ROOTS_NORM = [m._norm_path(str(Path(PROJ_DIR).parent))]
    #: The corpus has to live somewhere, and every writable somewhere in a test is under the
    #: OS temp tree, which `_EXCLUDE_FRAGMENTS` rejects as transient. That rule is real and has
    #: its own suite (`_test_memory_v3`); it is not what this proof is about, so the fragments
    #: that swallow THIS path are lifted here and only here.
    #:
    #: They are computed, not recognised by their spelling. The first version kept every
    #: fragment whose TEXT lacked "temp" and "tmp", which is a guess about how a temp directory
    #: is written down - and macOS writes it `/var/folders/.../T`, a fragment carrying neither
    #: word. So the suite lifted the two fragments that did not apply and kept the one that did:
    #: all seven sessions were refused with "is not a tracked project", nothing was written, and
    #: four checks reported an empty store on every macOS job of the first matrix run. Windows
    #: and Linux passed only because GitHub points TMPDIR at `D:\a\_temp` and
    #: `/home/runner/work/_temp`; the suite's trackability was a property of the runner's temp
    #: location and no line said so.
    #:
    #: The question a fragment answers is "does this path contain me", and that is the question
    #: asked here - of this path, on this machine, in the engine's own normalisation.
    _proj_tail = m._norm_path(PROJ_DIR) + m._SEP
    m._EXCLUDE_FRAGMENTS = [f for f in m._EXCLUDE_FRAGMENTS if f not in _proj_tail]

    tdir = store / "_transcripts"
    tdir.mkdir(parents=True, exist_ok=True)
    #: The two ranking neighbours land BEFORE the supersession story, so the displacement
    #: timeline and both as-of days are unchanged by their presence.
    order = [("GS-CACHE", "2026-02-27"), ("GS-MIGRATION", "2026-02-28"),
             ("GS-DB-OLD", "2026-03-01"), ("GS-PORT", "2026-03-02"), ("GS-BUG", "2026-03-03"),
             ("GS-OFFTOPIC", "2026-03-04"), ("GS-DB-NEW", "2026-03-05")]
    for marker, day in order:
        tp = G.session(tdir / f"{marker}.jsonl", cwd=PROJ_DIR, marker=marker, day=day)
        m.process_session(f"gs-{marker.lower()}", PROJ_DIR, tp, "SessionEnd", {})

    project = m.derive_project_from_cwd(PROJ_DIR)

    # The fixed corpus authorizes this version upgrade explicitly. Seed the
    # persisted deferred claim at the maintenance boundary, keeping the
    # historical same-title inputs and the existing judge/guard canaries.
    title = "production database version"
    old = m.typed_stem("2026-03-01", project, "decision", title)
    new = m.typed_stem("2026-03-05", project, "decision", title)
    older = store / "Decisions" / f"{old}.md"
    newer = store / "Decisions" / f"{new}.md"
    assert m._read_frontmatter_file(older).get("contested") == [new]
    # Build the pin from the fixed fixture statements and scope. The production
    # payload matcher and digest helper are part of what this proof exercises.
    def fixture_digest(path, marker, day):
        desc = TABLE[marker]["decisions"][0]["description"]
        payload = f"# 🎯 {title}\n\n{desc}"
        fields, body = m._read_frontmatter(path.read_text(encoding="utf-8"))
        assert (fields.get("project"), fields.get("type")) == (project, "decision")
        assert body.lstrip("\n").startswith(payload + f"\n\n**Project:** [[{project}]]\n**Date:** {day}\n")
        material = json.dumps([project, "decision", payload], ensure_ascii=False, separators=(",", ":"))
        return sha256(material.encode("utf-8")).hexdigest()

    older_digest = fixture_digest(older, "GS-DB-OLD", "2026-03-01")
    newer_digest = fixture_digest(newer, "GS-DB-NEW", "2026-03-05")
    claim = f"{older_digest}:{newer_digest}"
    text = newer.read_text(encoding="utf-8")
    m.write_atomic(newer, m._stamp_frontmatter(
        text, {"replacement_candidates": [old], "replacement_payloads": {old: claim}}))
    seeded = m._read_frontmatter_file(newer)
    assert seeded.get("replacement_candidates") == [old]
    assert seeded.get("replacement_payloads") == {old: claim}

    # The explicitly authorized pair goes through the real judge and guards.
    contested_before = len(m._iter_contested(project))
    try:
        cm = m._sibling("consolidate_memory")
        cm.adjudicate_contested(apply=True, has_llm=True)
    except Exception as exc:                               # noqa: BLE001 - recorded, not hidden
        adjudication = f"error: {type(exc).__name__}: {exc}"
    else:
        adjudication = "ran"
    contested_after = len(m._iter_contested(project))

    #: the guard path: a registered pattern, a tool action that matches it, and the hook's own
    #: PreToolUse entry - the branch a customer pays for on every tool call
    guard_out = []
    try:
        gmod = m._sibling("guards")
        gs = gmod.load_guards()
        gmod.register(gs, gmod.make_guard(r"eval\(", "eval on request data took the worker down",
                                          project=project))
        gmod.save_guards(gs)
        m.emit_pretooluse_guard({"tool_name": "Edit",
                                 "tool_input": {"file_path": "handler.py",
                                                "new_string": "value = eval(body)"}}, PROJ_DIR)
    except Exception as exc:                               # noqa: BLE001 - recorded, not hidden
        guard_out.append(f"error: {type(exc).__name__}: {exc}")

    #: the served payload itself, not just which notes came back. Without this the proof is blind
    #: to every change in what the reader is handed - which is exactly what track N moves.
    def payload(q):
        hits = m.pair_siblings(m.retrieve_relevant(project, q, 3))
        return [m._fact_line(h) for h in hits]

    queries = ["which database does the service use",
               "what port does the api listen on",
               "eval on user input"]
    recall = {q: [h.get("stem") or h.get("title") for h in
                  m.retrieve_relevant(project, q, 3)] for q in queries}
    asof = {day: [h.get("stem") or h.get("title") for h in m.as_of(project, day)]
            for day in ("2026-03-03", "2026-03-06")}

    served = {q: payload(q) for q in queries}
    snapshot = G.snapshot(store, {
        "recall": recall, "served": served,
        "served_chars": {q: sum(len(x) for x in v) for q, v in served.items()},
        "as_of": asof,
        "contested": [contested_before, contested_after],
        "adjudication": adjudication,
        "guard": guard_out,
    })

    # Verify both consumed authority fields and the retirement before omitting
    # these two exact empty frontmatter lines from this note's historical hash.
    fields = m._read_frontmatter_file(newer)
    assert fields.get("replacement_candidates") == [] and fields.get("supersedes") == [old]
    assert fields.get("replacement_payloads") == {}
    archived = store / "Decisions" / "Superseded" / older.name
    assert not older.exists() and archived.is_file()
    assert m._read_frontmatter_file(archived).get("superseded_via") == "judge"
    text = newer.read_text(encoding="utf-8")
    empty_authority = ("replacement_candidates: []", "replacement_payloads: {}")
    header, sep, body = text[4:].partition("\n---")
    assert text.startswith("---\n") and sep
    header_lines = header.split("\n")
    assert all(header_lines.count(line) == 1 for line in empty_authority)
    canonical_header = "\n".join(line for line in header_lines if line not in empty_authority)
    canonical = "---\n" + canonical_header + sep + body
    rel = newer.relative_to(store).as_posix()
    assert rel in snapshot["files"]
    snapshot["files"][rel] = sha256(G.mask(canonical, store).encode("utf-8")).hexdigest()[:16]
    return snapshot


#: The sandbox of the LAST run, kept so a fixture mismatch can print what actually differs.
#: A snapshot entry is a hash, so "this file differs" is where the message used to stop and the
#: next step was a guess - two matrix runs were spent guessing at `.processed_sessions.json`.
LAST_STORE: Path | None = None


def once() -> dict:
    global LAST_STORE
    LAST_STORE = make_sandbox(m, "golden_")
    return run_corpus(LAST_STORE)


# ── stability ───────────────────────────────────────────────────────────────────────
print("# the corpus is deterministic")
first = once()
second = once()
same = first == second
check("two runs of the corpus give the identical snapshot", same,
      "\n".join(G.diff(first, second)[:12]))
#: The precondition of every check below, and it had none. When the engine refuses PROJ_DIR the
#: corpus is skipped session by session, the store still holds the scaffolding it writes anyway,
#: and the three checks that follow compare empty against empty - four red lines, none of which
#: names the cause. This one does, and it is the first to read.
check("the golden project is a tracked project on this machine", m.is_tracked_project(PROJ_DIR),
      f"{PROJ_DIR} - the engine's own gate refuses it, so every session was skipped before it "
      f"was extracted, and everything below measures an empty store")

#: Counted over the notes, not over the files. `len(files) > 4` passed on a run that wrote no
#: note at all: a store carries its index, its guard file and its processed-session ledger
#: whether or not a single session was ingested, so the old count answered "did a store get
#: built" while claiming to answer "did the corpus write". Both are true here; only one is the
#: question.
NOTE_DIRS = ("Context/", "Decisions/", "Mistakes/", "Patterns/", "Sessions/")
notes = [f for f in first["files"] if f.startswith(NOTE_DIRS) and f.endswith(".md")]
check("the corpus wrote notes", len(notes) > 4,
      f"{len(notes)} notes among {len(first['files'])} files in the store")
check("the displacement machinery ran",
      first["contested"] != [0, 0] or any("Superseded" in f for f in first["files"]),
      f"contested {first['contested']}, adjudication {first['adjudication']}")
check("as_of answers both days", all(first["as_of"].values()),
      json.dumps(first["as_of"]))
check("recall answers every query", all(first["recall"].values()),
      json.dumps(first["recall"]))

fixture = HERE / "_golden_store_fixture.json"
if "--record" in sys.argv:
    fixture.write_text(json.dumps(first, indent=1, sort_keys=True) + "\n",
                       encoding="utf-8", newline="\n")
    print(f"  recorded {fixture}")
elif fixture.exists():
    want = json.loads(fixture.read_text(encoding="utf-8"))
    #: K50 (2026-09-25): a served line ends with its age against the WALL CLOCK - `_(~6mo)_` - and
    #: the corpus is dated 2026-02/03, so the fixture flipped on the calendar alone (GS-CACHE went
    #: ~6mo -> ~7mo on 2026-09-25; the fixture failed at HEAD too, and the canaries below passed
    #: for the wrong reason: their unmutated copy was already red). Only that token is removed
    #: before comparing; every served line must still carry one, so the label cannot vanish unseen.
    AGE = re.compile(r"\s*_\(~\d+[a-z]+\)_")

    def _undated(node):
        if isinstance(node, str):
            return AGE.sub("", node)
        if isinstance(node, list):
            return [_undated(x) for x in node]
        if isinstance(node, dict):
            out = {k: _undated(v) for k, v in node.items()}
            # K50 continuation: age labels roll length on the calendar (~9mo -> ~10mo), so
            # subtract each query's AGE match lengths from its recorded served_chars rather
            # than overwriting served_chars from served (keeps served_chars pinned).
            if isinstance(node.get("served"), dict) and isinstance(node.get("served_chars"), dict):
                out["served_chars"] = {
                    q: (
                        node["served_chars"][q]
                        - sum(len(m.group(0)) for x in node["served"][q] for m in AGE.finditer(x))
                        if q in node["served"] and isinstance(node["served_chars"][q], int)
                        else node["served_chars"][q]
                    )
                    for q in node["served_chars"]
                }
            return out
        return node

    served_lines = [ln for lines in first.get("served", {}).values() for ln in lines]
    check("every served line still carries its age label", bool(served_lines)
          and all(AGE.search(ln) for ln in served_lines),
          next((ln for ln in served_lines if not AGE.search(ln)), "no served lines"))
    check("the snapshot matches the recorded fixture (age labels aside - they follow the clock)",
          _undated(want) == _undated(first),
          "\n".join(G.diff(_undated(want), _undated(first), LAST_STORE)[:20]))
else:
    print("  [--] no fixture recorded yet (run with --record)")

# ── the canary: the proof must be able to fail ──────────────────────────────────────
#: Four functions the headline numbers are made of. `_canary_run.py` copies the package, injects
#: a `raise` into one of them and re-runs this corpus against the copy; if the snapshot still
#: matches, the proof never entered that function and certifies nothing about it.
CANARIES = ("_same_fact_verdict", "_replacement_guard", "as_of", "_same_replacement")

if F or "--no-canary" in sys.argv:
    print()
    print(f"golden store: {P} passed, {F} failed")
    sys.exit(1 if F else 0)

#: A raise proves the proof ENTERED a function. It does not prove the proof can see a change in
#: what that function RETURNS, and a ranking regression is exactly that: nothing crashes, one
#: number moves, an order changes.
#:
#: The first gate written here was 1.0, and it measured nothing. Instrumented 2026-09-19: the corpus
#: made 12 fusion calls, each over ONE or TWO candidates; in 8 of them the nudged candidate was
#: already first, so no epsilon could change anything, and in the other four the distance up to the
#: leader was a single number, 0.8628. `_calibrated_fusion` returns a logistic in (0,1), so a gate
#: of "1.0" asked for more than the entire range to be added to one of two candidates. That proves
#: the proof notices a FORCED PAIR FLIP; it is not a ranking resolution, and a fixture with no third
#: position has no order to lose in the first place. The bisection reported then (0.75 unnoticed,
#: 0.9 caught) was not a property of the fixture at all - it was that one gap, 0.8628.
#:
#: Two changes make the number mean something. The corpus gained two notes that share vocabulary
#: with the database question without answering it, so 8 of the 12 calls now rank THREE candidates;
#: and the mutation lifts the LOWEST-ranked score rather than an arbitrary one, so the epsilon a
#: bisection finds is the smallest ADJACENT gap in the ranking. Measured on this fixture: 0.00367
#: goes unnoticed, 0.004 is caught. (The raw fusion gap between those two candidates is 0.003669;
#: the end-to-end threshold is not identical to it because the recurrence tiebreak (+0.02·ln n·amb)
#: and the salience multiplier - 0.679 to 0.687 here, age decay - rescale every score after fusion.)
#:
#: The gate is written at 0.01: above the measured resolution, never below it, with enough room
#: that a harmless corpus drift does not turn it red for a reason that is not a regression.
NUDGE_TARGET = "_calibrated_fusion"
NUDGE = 0.01

print("# the proof itself is sensitive")
for target in CANARIES:
    r = subprocess.run([sys.executable, str(HERE / "_canary_run.py"), target],
                       capture_output=True, text=True, timeout=900)
    broke = r.returncode != 0
    check(f"a raise in {target} breaks the proof", broke,
          (r.stdout or r.stderr)[-400:] if not broke else "")

r = subprocess.run([sys.executable, str(HERE / "_canary_run.py"), NUDGE_TARGET,
                    f"--nudge={NUDGE}"], capture_output=True, text=True, timeout=900)
broke = r.returncode != 0
check(f"lifting the LAST-ranked score by {NUDGE} in {NUDGE_TARGET} breaks the proof - a "
      "reordering, not a crash", broke, (r.stdout or r.stderr)[-400:] if not broke else "")

print()
print(f"golden store: {P} passed, {F} failed")
sys.exit(1 if F else 0)
