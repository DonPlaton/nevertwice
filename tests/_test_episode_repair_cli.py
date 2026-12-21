"""The packaged repair command works in a fresh process without models or Git."""
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import _env_guard  # noqa: F401,E402
from _sandbox import make_sandbox  # noqa: E402
from nevertwice import episodic, episodic_store, memory_hook as m  # noqa: E402

root = make_sandbox(m, offline=True)
source = root / "source"
source.mkdir()
m._rebase_vault(source)
original = root / "source.txt"
original.write_bytes(b"Alice: As a single parent I chose Eastwood Agency.")
clean = episodic.extract_episodic_chunks(original.read_text(), session_date="2026-10-01")[0]
bad = clean.replace("single parent", "single parent [relationship status: single]")
stem = "episode-2026-10-01-cli-0"
m.save_embed_cache({stem: dict(ntype="pattern", project="audit", title="CLI fixture", desc=bad,
                             prevention="", confidence=0.9, recurrence=2)})
manifest = root / "manifest.json"
manifest.write_text(json.dumps({"schema": 1, "episodes": {stem: {
    "transcript": original.name, "sha256": hashlib.sha256(original.read_bytes()).hexdigest(), "date": "2026-10-01"}}}))
env = os.environ.copy()
env.update(OLLAMA_URL="http://127.0.0.1:1/api/generate", OLLAMA_EMBED_URL="http://127.0.0.1:1/api/embeddings")
before = {p.relative_to(source).as_posix(): p.read_bytes() for p in source.rglob("*") if p.is_file()}
output = root / "output"
command = [sys.executable, "-m", "nevertwice.repair_evidence", "--source-copy", str(source),
           "--output", str(output), "--sources", str(manifest)]
for apply in (False, True):
    proc = subprocess.run(command + (["--apply"] if apply else []), cwd=HERE.parent, env=env,
                          capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    report = json.loads(proc.stdout)
    assert report["repairs"] == 1 and report["llm_calls"] == 0 and report["vectors_recomputed"] == 0
    assert output.exists() == apply
    assert {p.relative_to(source).as_posix(): p.read_bytes() for p in source.rglob("*") if p.is_file()} == before
assert episodic_store.load(output)[stem]["desc"] == clean
m._rebase_vault(output)
assert m.load_embed_cache()[stem]["desc"] == clean
print("Fresh-process repair CLI: audit/apply, text-only index and canonical evidence passed")
