"""A Windows Git checkout must preserve canonical episode bytes and metadata."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import _env_guard  # noqa: F401,E402
from _sandbox import make_sandbox  # noqa: E402
from nevertwice import episodic_store, memory_hook as m  # noqa: E402

vault = make_sandbox(m, offline=True)
desc = "[Date: 2026-10-01 | Speaker: user] Exact mixed endings.\r\nSecond line.\n"
record = ("episode-2026-10-01-git-0", "pattern", "audit", "Git fixture", desc, "", 0.9)
saved = episodic_store.persist(vault, "git-fixture", "audit", [record], {})
source = saved[0][7]["episode_source"]
original = (vault / source).read_bytes()


def git(*args):
    return subprocess.run(["git", "-C", str(vault), "-c", "core.autocrlf=true",
                           "-c", "core.safecrlf=false", "-c", "user.name=Fixture",
                           "-c", "user.email=fixture@example.invalid", *args],
                          check=True, capture_output=True, timeout=30)


git("init", "-q")
git("add", "--", "Episodes")
git("commit", "-qm", "test: preserve canonical episodic evidence")
clone_parent = make_sandbox(m, offline=True)
clone = clone_parent / "clone"
subprocess.run(["git", "-c", "core.autocrlf=true", "-c", "core.safecrlf=false",
                "clone", "--quiet", "--no-hardlinks", str(vault), str(clone)],
               check=True, capture_output=True, timeout=30)
assert (clone / source).read_bytes() == original, "Git checkout changed canonical episode bytes"
assert episodic_store.load(clone)[record[0]]["desc"] == desc
print("  ok   Git commit/clone with autocrlf preserves exact episode bytes and parsed evidence")

# Human editors can use CRLF frontmatter while the evidence body stays exact.
header, body = original.split(b"\n---\n", 1)
(clone / source).write_bytes(header.replace(b"\n", b"\r\n") + b"\r\n---\r\n" + body)
assert episodic_store.load(clone)[record[0]]["desc"] == desc
print("  ok   CRLF frontmatter parses without normalizing evidence body bytes")
print("\nEpisode Git round trip: 2 passed, 0 failed")
