"""Concurrent sessions and sibling agents retain canonical evidence and Git history."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(HERE), str(ROOT)]
import _env_guard  # noqa: F401,E402
from _sandbox import make_sandbox  # noqa: E402
from nevertwice import api, episodic_store, memory_hook as m  # noqa: E402

# The optional target is an immutable old-source baseline, never a different oracle.
source_root = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else ROOT
completed_scenarios = 0
for mode in ("distinct-sessions", "one-parent-session", "duplicate-source"):
    vault = make_sandbox(m, prefix="nw_concurrent_", offline=True)
    children = []
    try:
        for ordinal in range(4):
            if mode == "distinct-sessions":
                session = f"session-{ordinal}-shared"
            elif mode == "one-parent-session":
                session = f"parent-session-shared/child-{ordinal}-shared"
            else:
                session = "same-source-shared"
            children.append(subprocess.Popen(
                [sys.executable, str(HERE / "_session_writer_child.py"), str(vault), str(ordinal), session, str(source_root), mode],
                cwd=ROOT, env=os.environ.copy(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, text=True, encoding="utf-8"))
        with ThreadPoolExecutor(max_workers=4) as pool:
            ready = [pool.submit(child.stdout.readline) for child in children]
            assert all(f.result(timeout=15).strip() == "READY" for f in ready)
        for child in children:
            child.stdin.write("GO\n")
            child.stdin.flush()
        results = []
        for child in children:
            # communicate closes stdin itself; no externally closed pipe is passed.
            output, errors = child.communicate(timeout=60)
            assert child.returncode == 0, errors + output
            results.append(json.loads(output.strip()))
        assert {r["agent"] for r in results} == {f"writer{i}" for i in range(4)}
        expected = 1 if mode == "duplicate-source" else 4
        assert sum(bool(r["stored"]) for r in results) == expected, results
        assert sum(r["fixture_extract_calls"] for r in results) == expected, results
        m._rebase_vault(vault)
        episodes = episodic_store.load(vault)
        assert len(episodes) == expected, (mode, list(episodes))
        stored = [r for r in results if r["stored"]]
        for result in stored:
            ordinal = int(result["agent"].removeprefix("writer"))
            marker = "fixture-shared-cypress" if mode == "duplicate-source" else f"fixture-ember-{ordinal}-cypress"
            assert sum(marker in row["desc"] for row in episodes.values()) == 1
            hits = api.recall(marker, "audit", k=10, rerank=False, xrerank=False)
            assert any(marker in h["description"] for h in hits), (mode, marker, hits)
            notes = list((vault / "Patterns").glob("*.md"))
            matched = [p for p in notes if marker in p.read_text(encoding="utf-8")]
            assert matched, (mode, marker)
            # Typed-note provenance is a session link; the agent is stored on that
            # session, not required inline on every derived note.
            for note in matched:
                session_ref = m._read_frontmatter_file(note).get("session")
                sources = list((vault / "Sessions").rglob(f"{session_ref}.md")) if session_ref else []
                assert any(m._read_frontmatter_file(p).get("agent") == result["agent"]
                           for p in sources), f"{mode}: source author is not traceable for writer {ordinal}"
        assert not (vault / ".lock").exists(), f"{mode}: writer left an active lock"
        tracked = subprocess.check_output(["git", "-C", str(vault), "ls-files", "-z"]).decode().split("\0")
        assert all(row["episode_source"] in tracked for row in episodes.values())
        commits = int(subprocess.check_output(["git", "-C", str(vault), "rev-list", "--count", "HEAD"]))
        assert commits >= expected, (mode, commits)
        assert subprocess.check_output(["git", "-C", str(vault), "status", "--porcelain"]).strip() == b""
        print(f"  ok   {mode}: four attempts, {expected} stored sources, traceable authors, recall and Git commits")
        completed_scenarios += 1
    finally:
        for child in children:
            if child.poll() is None:
                child.kill()
                child.communicate(timeout=10)
assert completed_scenarios == 3, "not every required concurrent scenario executed"
print("Concurrent capture scenarios: 3 passed, 0 failed")
