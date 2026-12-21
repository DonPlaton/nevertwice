"""Canonical title edits receive the same secret redaction as body edits."""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import _env_guard  # noqa: F401,E402
from _sandbox import make_sandbox  # noqa: E402
from nevertwice import episodic_store, memory_hook as m  # noqa: E402

vault = make_sandbox(m, offline=True)
stem = "episode-2026-10-01-title-0"
episodic_store.persist(vault, "title-source", "audit", [(stem, "pattern", "audit", "Safe title",
                        "[Date: 2026-10-01 | Speaker: user] Marker amber-title-431.", "", 0.9)], {})
entry = episodic_store.load(vault)[stem]
hit = m._hit(stem, entry)
path = vault / entry["episode_source"]
secret = "sk-" + "d" * 40
path.write_bytes(path.read_bytes().replace(b"Safe title", ("Edited title " + secret).encode()))
for formatter in (m._fact_line, m._cross_line):
    text = formatter(hit)
    assert "amber-title-431" in text and "Edited title" in text
    assert secret not in text, "manual canonical title leaked a fixture secret"
print("R5 edited title redaction: passed")
