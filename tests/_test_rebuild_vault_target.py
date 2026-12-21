"""RM2 target routing through the real maintenance CLI and engine."""
from __future__ import annotations

from contextlib import closing, contextmanager, redirect_stdout
from hashlib import sha256
from io import BytesIO, StringIO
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


ROOT = next(path for path in Path(__file__).resolve().parents
            if (path / "tests/_env_guard.py").is_file())
COMMAND = [sys.executable, "-X", "utf8", "-B", str(Path(__file__).resolve())]
PREFIX = "nwtest_rm2_requested_"
DERIVED = ("Index.md", ".index.sqlite")
CONTEXT_PATHS = ("VAULT", "EMBED_CACHE", "EMBED_META", "LOG_FILE", "PROCESSED_DB",
                 "STATUS_FILE", "PROMPT_RECALL_STATE_DIR")
RESULT = "RM2_RESULT "


def deny_network(event, args):
    if event == "socket.connect":
        raise AssertionError("Network is forbidden in the RM2 regression")


def load_cli(shape):
    sys.addaudithook(deny_network)
    sys.path[:0] = [str(ROOT / "tests"), str(ROOT)]
    import _env_guard
    import sandbox_guard

    os.environ["NEVERTWICE_EMBED_PROVIDER"] = "ollama"
    if shape == "flat":
        import store_version
    else:
        assert shape == "package"
        from nevertwice import store_version
        assert not {"memory_hook", "index_sqlite", "embed_index"} & sys.modules.keys()
    m = store_version.m
    expected = "memory_hook" if shape == "flat" else "nevertwice.memory_hook"
    assert m.__name__ == expected
    assert Path(m.VAULT).resolve() == Path(_env_guard._TMP_HOME).resolve()
    sandbox_guard.verify()
    return store_version, sandbox_guard


def seed(m, vault, name):
    previous = m.VAULT
    m._rebase_vault(vault)
    try:
        assert m.acquire_lock(timeout_s=2), "Fixture must own the real writer lease"
        try:
            (vault / "Context").mkdir()
            (vault / "Context" / f"{name}-project.md").write_text(f"# {name} project\n", encoding="utf-8")
            (vault / "Patterns").mkdir()
            entries = {}
            for suffix in ("primary", "tail"):
                stem = f"2026-01-14-audit-pattern-{name}-{suffix}"
                title = f"{name} {suffix} title"
                desc = f"{name} {suffix} evidence."
                (vault / "Patterns" / f"{stem}.md").write_text(f"# {title}\n\n{desc}\n", encoding="utf-8")
                entries[stem] = {"ntype": "pattern", "project": "audit", "title": title,
                                 "desc": desc, "prevention": "", "vec": [1.0, 0.0]}
            primary, tail = tuple(entries)
            assert m.save_embed_cache({primary: entries[primary]})
            m.save_embed_meta({"model": m.embed_signature(), "prefixed": False})
            assert m.save_embed_cache(entries, put={tail: entries[tail]})
            assert tail not in json.loads(m.EMBED_CACHE.read_bytes())
            assert (vault / ".embeddings_cache.json.journal").is_file()
            (vault / "Index.md").write_bytes(f"# Old {name} index\n".encode("utf-8"))
            with closing(sqlite3.connect(vault / ".index.sqlite")) as db:
                db.execute("CREATE TABLE previous_index(marker TEXT)")
                db.execute("INSERT INTO previous_index VALUES (?)", (name,))
                db.commit()
        finally:
            m.release_lock()
    finally:
        m._rebase_vault(previous)


def snapshot(vault):
    return {file.relative_to(vault).as_posix(): sha256(file.read_bytes()).hexdigest()
            for file in vault.rglob("*") if file.is_file()}


def changed(before, after):
    return sorted(path for path in before.keys() | after.keys() if before.get(path) != after.get(path))


def context(m):
    return {name: str(getattr(m, name)) for name in CONTEXT_PATHS}


def cli(sv, vault, *flags):
    output = StringIO()
    argv = ["nevertwice-store", "--vault", str(vault), *flags, "--json"]
    with patch.object(sys, "argv", argv), redirect_stdout(output):
        status = sv.main()
    return status, json.loads(output.getvalue())


def lock_owner(vault):
    sv, sandbox = load_cli("flat")
    m = sv.m
    assert vault.name.startswith(PREFIX) and vault.is_dir()
    assert vault.is_relative_to(Path(tempfile.gettempdir()).resolve())
    m._rebase_vault(vault)
    sandbox.verify_no_live_paths()
    assert m.acquire_lock(timeout_s=2) and m.holds_lock()
    try:
        print("RM2_LOCK_READY", flush=True)
        sys.stdin.readline()
    finally:
        m.release_lock()


@contextmanager
def hold_writer(vault):
    with subprocess.Popen([*COMMAND, "--hold", str(vault)], cwd=ROOT, text=True,
                          encoding="utf-8", stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE) as owner:
        try:
            assert owner.stdout.readline() == "RM2_LOCK_READY\n", "Writer did not acquire the real lease"
            yield owner.pid
        finally:
            owner.stdin.close()
        assert owner.wait(timeout=5) == 0, owner.stderr.read()


def read_indexes(vault):
    index_path = vault / "Index.md"
    sqlite_path = vault / ".index.sqlite"
    index = index_path.read_text(encoding="utf-8") if index_path.is_file() else ""
    rows = None
    if sqlite_path.is_file():
        with closing(sqlite3.connect(sqlite_path.as_uri() + "?mode=ro", uri=True)) as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='notes'").fetchone():
                rows = db.execute("SELECT stem, descr FROM notes ORDER BY stem").fetchall()
    return {"requested_context": "[[requested-project]]" in index,
            "configured_context": "[[configured-project]]" in index, "rows": rows}


def exercise(sv, action, configured, requested):
    m = sv.m
    before_a, before_b = snapshot(configured), snapshot(requested)
    if action == "success":
        code, report = cli(sv, requested, "--rebuild", "--apply")
        observed = {"status": code, "ok": report["ok"], "right_target": report["vault"] == str(requested),
                    "indexes": read_indexes(requested)}
    elif action == "busy":
        with hold_writer(requested) as owner:
            assert not (configured / ".lock").exists()
            assert int((requested / ".lock").read_text()) == owner
            locked_b = snapshot(requested)
            attempts = []
            acquire = m.acquire_lock

            def bounded_acquire(*args, **kwargs):
                acquired = acquire(timeout_s=0.05)
                attempts.append([Path(m.VAULT).resolve() == requested, acquired])
                return acquired

            with patch.object(m, "acquire_lock", side_effect=bounded_acquire):
                code, report = cli(sv, requested, "--rebuild", "--apply")
            observed = {"status": code, "ok": report["ok"], "removed": report.get("removed", []),
                        "attempts": attempts, "locked_b_changed": changed(locked_b, snapshot(requested))}
    elif action == "direct":
        report = sv.rebuild(requested, dry_run=False)
        observed = {"ok": report["ok"], "removed": report.get("removed", []),
                    "rebuilt": report.get("rebuilt", [])}
    elif action == "read-only":
        preview_code, preview = cli(sv, requested, "--rebuild")
        digest_code, digest = cli(sv, requested, "--digest", "--rebuild", "--apply")
        observed = {"codes": [preview_code, digest_code], "dry_run": preview["dry_run"],
                    "planned": sorted(preview["would_rebuild"]),
                    "right_targets": all(row["vault"] == str(requested) for row in (preview, digest)),
                    "index_digest": digest["digest"]["Index.md"]}
    else:
        assert action == "abort"
        model_inputs = []

        def model_response(request, **kwargs):
            if request == m.OLLAMA_TAGS_URL:
                return BytesIO(b'{"models": []}')
            assert request.full_url == m.OLLAMA_EMBED_URL
            model_inputs.append(json.loads(request.data)["input"])
            return BytesIO(b'{"embeddings": []}')

        with patch.object(urllib.request, "urlopen", side_effect=model_response):
            try:
                code, _ = cli(sv, requested, "--rebuild", "--apply", "--include-embeddings")
            except SystemExit as exc:
                code = exc.code
        observed = {"status": code, "requests": len(model_inputs),
                    "right_inputs": bool(model_inputs) and all("requested" in text for text in model_inputs),
                    "released": not (requested / ".lock").exists()}

    observed["a_changed"] = changed(before_a, snapshot(configured))
    observed["b_changed"] = changed(before_b, snapshot(requested))
    return observed


def child(shape, action):
    sv, sandbox = load_cli(shape)
    m = sv.m
    configured = Path(m.VAULT).resolve()
    with tempfile.TemporaryDirectory(prefix=PREFIX, dir=configured.parent) as directory:
        requested = Path(directory).resolve()
        seed(m, configured, "configured")
        seed(m, requested, "requested")
        sandbox.verify_no_live_paths()
        prior_context = context(m)
        observed = exercise(sv, action, configured, requested)
        observed["restored"] = context(m) == prior_context
    print(RESULT + json.dumps(observed), flush=True)


class RebuildVaultTarget(unittest.TestCase):
    def invoke(self, shape, action):
        process = subprocess.run([*COMMAND, "--child", shape, action], cwd=ROOT, text=True,
                                 encoding="utf-8", capture_output=True, timeout=20, check=False)
        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        rows = [line.removeprefix(RESULT) for line in process.stdout.splitlines() if line.startswith(RESULT)]
        self.assertEqual(len(rows), 1, process.stdout + process.stderr)
        return json.loads(rows[0])

    def test_cli_rebuilds_requested_indexes_and_restores_binding(self):
        expected_rows = [[f"2026-01-14-audit-pattern-requested-{suffix}", f"requested {suffix} evidence."]
                         for suffix in ("primary", "tail")]
        for shape in ("flat", "package"):
            with self.subTest(shape=shape):
                observed = self.invoke(shape, "success")
                self.assertEqual(observed["indexes"], {"requested_context": True, "configured_context": False,
                                                       "rows": expected_rows}, observed)
                self.assertEqual((observed["status"], observed["ok"], observed["right_target"],
                                  observed["a_changed"], observed["restored"]), (0, True, True, [], True), observed)

    def test_cli_refuses_requested_vault_with_live_writer(self):
        for shape in ("flat", "package"):
            with self.subTest(shape=shape):
                observed = self.invoke(shape, "busy")
                self.assertEqual(observed, {"status": 1, "ok": False, "removed": [],
                                            "attempts": [[True, False]], "locked_b_changed": [],
                                            "a_changed": [], "b_changed": [], "restored": True})

    def test_direct_apply_refuses_mismatch_and_cli_previews_remain_read_only(self):
        expected_digest = sha256(b"# Old requested index\n").hexdigest()[:16]
        for shape in ("flat", "package"):
            with self.subTest(shape=shape, action="direct"):
                observed = self.invoke(shape, "direct")
                self.assertEqual(observed, {"ok": False, "removed": [], "rebuilt": [],
                                            "a_changed": [], "b_changed": [], "restored": True})
            with self.subTest(shape=shape, action="read-only"):
                observed = self.invoke(shape, "read-only")
                self.assertEqual(observed, {"codes": [0, 0], "dry_run": True, "planned": sorted(DERIVED),
                                            "right_targets": True, "index_digest": expected_digest,
                                            "a_changed": [], "b_changed": [], "restored": True})

    def test_embedding_abort_restores_prior_binding(self):
        for shape in ("flat", "package"):
            with self.subTest(shape=shape):
                observed = self.invoke(shape, "abort")
                self.assertEqual((observed["status"], observed["requests"], observed["right_inputs"],
                                  observed["released"], observed["a_changed"], observed["restored"]),
                                 (3, 2, True, True, [], True), observed)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--hold"]:
        lock_owner(Path(sys.argv[2]).resolve())
    elif sys.argv[1:2] == ["--child"]:
        child(*sys.argv[2:])
    else:
        try:
            unittest.main(verbosity=2)
        except SystemExit as status:
            sys.exit(status.code)
