"""The package rebuild runs each real worker in the same leased engine."""
from __future__ import annotations

from contextlib import closing
from io import BytesIO
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import urllib.request

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "tests" / "_env_guard.py").is_file())
STEM = "pattern-2026-01-14-audit-package"
TITLE = "Packaged maintenance fixture"
DESC = "A canonical note for the packaged rebuild."
NEW_VECTOR = [0.6, 0.8]


def deny_network(event, args):
    if event == "socket.connect":
        raise AssertionError("No network is allowed in this local regression")


def run_package():
    sys.addaudithook(deny_network)
    sys.path[:0] = [str(ROOT / "tests"), str(ROOT)]
    import _env_guard
    os.environ["NEVERTWICE_EMBED_PROVIDER"] = "ollama"
    os.environ["NEVERTWICE_EMBED_MODEL"] = "package-rebuild-fixture"
    from nevertwice import store_version

    m = store_version.m
    vault = m.VAULT.resolve()
    assert m.__name__ == "nevertwice.memory_hook"
    assert vault == Path(_env_guard._TMP_HOME).resolve()
    assert vault.is_relative_to(Path(tempfile.gettempdir()).resolve())
    assert not {"memory_hook", "index_sqlite", "embed_index"} & sys.modules.keys()

    assert m.acquire_lock(timeout_s=2), "fixture must own the real writer lease"
    try:
        note = vault / "Patterns" / (STEM + ".md")
        note.parent.mkdir()
        body = f"# {TITLE}\n\n## Description\n\n{DESC}\n"
        note.write_text(body, encoding="utf-8")
        assert m.save_embed_cache({STEM: {"ntype": "pattern", "project": "audit", "title": TITLE,
                                         "desc": DESC, "prevention": "", "vec": [1.0, 0.0]}})
    finally:
        m.release_lock()

    requests = []

    def model_response(request, **kwargs):
        if request == m.OLLAMA_TAGS_URL:
            return BytesIO(b'{"models": []}')
        assert request.full_url == m.OLLAMA_EMBED_URL
        requests.append(json.loads(request.data)["input"])
        return BytesIO(json.dumps({"embeddings": [NEW_VECTOR]}).encode("utf-8"))

    stages = {("_engine_cards.py", "rebuild_index"): "lexical",
              ("index_sqlite.py", "build"): "sqlite",
              ("embed_index.py", "_run_embed"): "embedding"}
    observations = []

    def observe(frame, event, arg):
        if event == "call":
            kind = stages.get((os.path.basename(frame.f_code.co_filename), frame.f_code.co_name))
            if kind:
                state = frame.f_globals if kind == "lexical" else vars(frame.f_globals["m"])
                observations.append({"stage": kind, "engine": state["__name__"],
                                     "same_engine": state is vars(m), "same_vault": state["VAULT"] == vault,
                                     "held": state["holds_lock"]()})

    with patch.object(urllib.request, "urlopen", side_effect=model_response):
        previous = sys.getprofile()
        try:
            sys.setprofile(observe)
            outcome = store_version.rebuild(vault, dry_run=False, include_embeddings=True)
        finally:
            sys.setprofile(previous)

    with closing(sqlite3.connect((vault / ".index.sqlite").as_uri() + "?mode=ro", uri=True)) as db:
        sql_rows = db.execute("SELECT stem, dim FROM notes ORDER BY stem").fetchall()
    print(json.dumps({
        "ok": outcome["ok"], "stages": observations, "requests": requests,
        "lexical_index": (vault / "Index.md").is_file(), "sql_rows": sql_rows,
        "vector": json.loads(m.EMBED_CACHE.read_bytes())[STEM]["vec"],
        "source_unchanged": note.read_text(encoding="utf-8") == body,
        "released": not m.holds_lock() and not (vault / ".lock").exists(),
    }))


class PackageRebuildMaintenance(unittest.TestCase):
    def test_package_rebuild_shares_engine_and_lease(self):
        command = [sys.executable, "-X", "utf8", "-B", str(Path(__file__).resolve()), "--worker"]
        result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True,
                                encoding="utf-8", timeout=20, check=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        observed = json.loads(result.stdout)
        self.assertTrue(observed["ok"] and observed["released"], observed)
        self.assertTrue(observed["source_unchanged"] and observed["lexical_index"], observed)
        self.assertTrue(any(DESC in text for text in observed["requests"]), observed)
        self.assertEqual(observed["vector"], NEW_VECTOR, observed)
        self.assertEqual(observed["sql_rows"], [[STEM, len(NEW_VECTOR)]], observed)
        self.assertEqual({row["stage"] for row in observed["stages"]}, {"lexical", "sqlite", "embedding"})
        violations = [row for row in observed["stages"]
                      if not (row["same_engine"] and row["same_vault"] and row["held"])]
        self.assertEqual(violations, [], observed)


if __name__ == "__main__":
    if sys.argv[1:] == ["--worker"]:
        run_package()
    else:
        try:
            unittest.main(verbosity=2)
        except SystemExit as status:
            sys.exit(status.code)
