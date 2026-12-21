"""R1 cannot publish unservable source identities or resurrect deleted evidence."""
import hashlib
import json
import sys
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import _env_guard  # noqa: F401,E402
from _sandbox import make_sandbox  # noqa: E402
from nevertwice import episodic_store, memory_hook as m, repair_evidence as repair  # noqa: E402

failures = []


def check(label, value):
    print(("ok " if value else "FAIL ") + label)
    if not value:
        failures.append(label)


for scenario in ("wrong-owner", "wrong-stem-hash", "deleted-source"):
    root = make_sandbox(m, offline=True)
    source = root / "source"
    source.mkdir()
    m._rebase_vault(source)
    stem = "episode-2026-10-01-authority-0"
    episodic_store.persist(source, "authority-session", "audit", [(stem, "pattern", "audit", "Authority fixture",
                            "[Date: 2026-10-01 | Speaker: user] Exact amber-evidence-431.", "", 0.9)], {})
    entry = episodic_store.load(source)[stem]
    m.save_embed_cache({stem: entry})
    path = source / entry["episode_source"]
    if scenario == "wrong-owner":
        owner = episodic_store._read(path)[1]
        path.write_bytes(path.read_bytes().replace(owner.encode(), ("0" * 32).encode()))
    elif scenario == "wrong-stem-hash":
        path.rename(path.with_name(path.name[:33] + "0" * 16 + ".md"))
    else:
        path.unlink()
    original = {p.relative_to(source).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in source.rglob("*") if p.is_file()}
    manifest = root / "sources.json"
    manifest.write_text(json.dumps({"schema": 1, "episodes": {}}))
    output = root / "output"
    refused = False
    with patch.object(m, "embed_text", side_effect=AssertionError("identity repair called a model")):
        try:
            repair.repair_copy(source, output, manifest, apply=True, engine=m)
        except ValueError:
            refused = True
    if scenario == "deleted-source":
        check("deliberately deleted canonical evidence permits a clean copy", not refused and output.exists())
        if output.exists():
            m._rebase_vault(output)
            check("deleted evidence is absent from the derived cache", stem not in m.load_embed_cache())
            check("deleted evidence has no canonical replacement", episodic_store.load(output) == {})
    else:
        check(scenario + " refuses publication", refused and not output.exists())
    check(scenario + " leaves original copy unchanged",
          {p.relative_to(source).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
           for p in source.rglob("*") if p.is_file()} == original)
assert not failures, failures
print("R1 canonical identity and deletion authority passed")
