"""Standalone regression for the shared writer lease of principle promotion."""

from __future__ import annotations

from contextlib import ExitStack, closing, contextmanager, redirect_stderr, redirect_stdout
from datetime import date
import hashlib
import io
import json
import os
from pathlib import Path
from queue import Queue
import sqlite3
import subprocess
import sys
import tempfile
from threading import Thread
import unittest
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
ROOT = next(path for path in (HERE, *HERE.parents)
            if (path / "tests" / "_env_guard.py").is_file()
            and (path / "nevertwice" / "principles.py").is_file())
sys.path[:0] = [str(ROOT / "tests"), str(ROOT)]
import _env_guard  # noqa: F401,E402
from _sandbox import make_sandbox  # noqa: E402

os.environ.update(NEVERTWICE_EXTRACT_MODE="code", NEVERTWICE_CROSS_PROJECT="off",
                  NEVERTWICE_PRINCIPLE_PROMOTE="1", NEVERTWICE_GUARD_PACK="0")

from nevertwice import api, consolidate_memory, memory_hook as m, principles  # noqa: E402


TITLE = "Juniper acknowledgement rule"
DESCRIPTION = "Persist the juniper acknowledgement only after the durable receipt is recorded."
PROJECT = "lease_f8"
SESSION = "principles-lease-f8-capture"
WAIT = 20
EXPECTED_TEST_COUNT = 7
WIRE_OUT = sys.stdout


def refuse_network(event, args):
    if event in {"socket.connect", "socket.getaddrinfo", "socket.gethostbyname"}:
        raise AssertionError(f"Unexpected network use in the F8 fixture: {event}")


sys.addaudithook(refuse_network)


def fixture_extraction():
    return {"project_relevant": True, "session_summary": "Juniper acknowledgement.",
            "patterns": [], "mistakes": [],
            "decisions": [{"title": TITLE, "description": DESCRIPTION, "confidence": 0.9}]}


def emit(event: str, **data):
    print(json.dumps({"event": event, "pid": os.getpid(), **data}, sort_keys=True),
          file=WIRE_OUT, flush=True)


def expect_command(expected: str):
    command = sys.stdin.readline().strip()
    if command != expected:
        raise AssertionError(f"Expected {expected!r}, got {command!r}")


def worker(vault: Path, role: str, universal: str):
    if (vault.resolve(strict=True) != vault or vault.parent != Path(tempfile.gettempdir()).resolve()
            or not vault.name.startswith("nw_f8_principles_")):
        raise AssertionError("F8 worker requires an owned disposable test directory")
    m.PROJECTS_ROOT = vault / "transcripts"
    m._rebase_vault(vault)
    if m.VAULT != vault or principles.m is not m or api.m is not m:
        raise AssertionError("Worker does not share the fixture vault and engine")

    if role == "capture":
        obtained = m.try_acquire_lock()
        if obtained:
            m.release_lock()
        emit("probe", obtained=obtained)
        expect_command("CAPTURE")
        with (patch.object(m, "llm_available", return_value=True),
              patch.object(m, "generate_json", return_value=fixture_extraction()) as generate,
              patch.object(m, "embed_text", return_value=None),
              patch.object(m, "embedder_available", return_value=False),
              patch.object(m, "git_autocommit"),
              redirect_stdout(sys.stderr)):
            result = api.capture_session(f"User: {DESCRIPTION}\nAssistant: Recorded.",
                                         project=PROJECT, session_id=SESSION, agent="codex",
                                         cwd=str(vault / "project"), date=date.today().isoformat())
        emit("captured", result=result, fixture_extractions=generate.call_count)
        return

    original_scan = principles._live_principle_candidates
    source_owners = []

    def observe_scan():
        source_owners.append(m.holds_lock())
        return original_scan()

    with patch.object(principles, "_live_principle_candidates", side_effect=observe_scan):
        if role == "promote":
            original_save = m.save_embed_cache

            def park_before_save(cache, **kwargs):
                if not (vault / "Patterns" / "Archive" / "Superseded" / f"{universal}.md").is_file():
                    raise AssertionError("Retirement did not precede cache publication")
                if not cache or universal in cache:
                    raise AssertionError("Expected a nonempty retirement snapshot without U")
                emit("before-save", owns_lease=m.holds_lock(),
                     scan_owners=source_owners, cache_keys=sorted(cache))
                expect_command("CONTINUE")
                return original_save(cache, **kwargs)

            with (patch.object(m, "save_embed_cache", side_effect=park_before_save),
                  redirect_stdout(sys.stderr)):
                status = principles.main(["--apply"])
            emit("promoted", status=status, lock_owner=m._lock_holder_pid())
        elif role in {"busy-api", "busy-cli"}:
            # Shorten the wait while retaining the real interprocess lock attempt.
            with (patch.object(m, "acquire_lock", side_effect=lambda *a, **k: m.try_acquire_lock()),
                  redirect_stdout(sys.stderr)):
                try:
                    if role == "busy-api":
                        principles.promote(apply=True)
                        status = 0
                    else:
                        status = principles.main(["--apply"])
                except (RuntimeError, SystemExit) as exc:
                    emit("refused", detail=str(exc), lock_owner=m._lock_holder_pid(),
                         scan_owners=source_owners)
                else:
                    emit("returned", status=status, lock_owner=m._lock_holder_pid(),
                         scan_owners=source_owners)
        else:
            raise AssertionError(f"Unknown F8 worker role: {role!r}")


def child_line(child: subprocess.Popen) -> dict:
    result = Queue(maxsize=1)
    Thread(target=lambda: result.put(child.stdout.readline()), daemon=True).start()
    return json.loads(result.get(timeout=WAIT))


def send(child: subprocess.Popen, command: str):
    child.stdin.write(command + "\n")
    child.stdin.flush()


def complete(child: subprocess.Popen) -> dict:
    output, errors = child.communicate(timeout=WAIT)
    print(f"child {child.pid} exit={child.returncode}\nstdout={output}\nstderr={errors}", flush=True)
    if child.returncode != 0:
        raise AssertionError(f"Unexpected child exit {child.returncode} for PID {child.pid}")
    return json.loads(output)


def vault_snapshot(vault: Path) -> dict[str, str]:
    paths = [p for p in vault.glob("*.md") if p.is_file()]
    for folder in ("Decisions", "Mistakes", "Patterns", "Sessions"):
        paths.extend((vault / folder).rglob("*.md"))
    for prefix in (".embeddings_cache.json", ".embeddings_meta.json", ".index.sqlite",
                   ".processed_sessions.json"):
        paths.extend(vault.glob(prefix + "*"))
    return {p.relative_to(vault).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}


def indexed_text(vault: Path) -> dict[str, str]:
    path = vault / ".index.sqlite"
    if path.with_name(".index.sqlite-wal").exists():
        raise AssertionError("Expected a closed, checkpointed SQLite fixture")
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as connection:
        return dict(connection.execute("SELECT stem, descr FROM notes"))


def cache_witness(vault: Path) -> dict:
    snapshot = vault / ".embeddings_cache.json"
    journal = snapshot.with_name(snapshot.name + ".journal")
    records = [json.loads(line) for line in journal.read_bytes().splitlines()] if journal.exists() else []
    return {"snapshot_keys": sorted(json.loads(snapshot.read_bytes())),
            "journal_puts": [record["put"] for record in records if "put" in record],
            "journal_present": journal.exists()}


class PrinciplesWriterLease(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        self.vault = make_sandbox(m, prefix="nw_f8_principles_", offline=True)
        (self.vault / "project").mkdir()
        self.day = date.today().isoformat()
        children = ExitStack()
        self.addCleanup(children.close)
        self.children = children
        with self.lease():
            self.universal = self.write_pattern(m.UNIVERSAL_PROJECT, "Retired portable rule",
                                                "Use a signed token for an obsolete service.")
            self.anchor = self.write_pattern("fixture_anchor", "Independent anchor",
                                             "Keep the spiral fixture independent.")
        self.old = self.vault / "Patterns" / f"{self.universal}.md"
        self.archived = self.old.parent / "Archive" / "Superseded" / self.old.name
        self.old_bytes = self.old.read_bytes()
        self.assertEqual(set(m.load_embed_cache()), {self.universal, self.anchor})
        self.assertEqual(set(indexed_text(self.vault)), {self.universal, self.anchor})
        self.assertNotIn(SESSION, m.load_processed())

    @contextmanager
    def lease(self):
        self.assertTrue(m.try_acquire_lock())
        try:
            yield
        finally:
            m.release_lock()

    def write_pattern(self, project: str, title: str, description: str) -> str:
        stem = m.write_typed_note("Patterns", {"title": title, "description": description},
                                  project, self.day, [], "pattern")
        self.assertTrue(stem)
        self.assertTrue(m.register_note_text([(stem, "pattern", project, title, description, "")]))
        return stem

    def child(self, role: str) -> subprocess.Popen:
        argv = [sys.executable, "-I", "-B", "-X", "utf8", str(Path(__file__).resolve()),
                "--f8-worker", str(self.vault), role, self.universal]
        child = subprocess.Popen(argv, cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE, text=True, encoding="utf-8")

        def cleanup():
            if child.returncode is None:
                if child.poll() is None:
                    child.kill()
                stdout, stderr = child.communicate(timeout=WAIT)
                print(f"cleanup child {child.pid} exit={child.returncode}\n{stdout}\n{stderr}", flush=True)
            for stream in (child.stdin, child.stdout, child.stderr):
                stream.close()

        self.children.callback(cleanup)
        print(f"started child {child.pid} argv={json.dumps(argv)}", flush=True)
        return child

    def test_standalone_retirement_preserves_concurrent_capture(self):
        promoter = self.child("promote")
        barrier = child_line(promoter)
        self.assertEqual((barrier["event"], barrier["pid"], barrier["cache_keys"]),
                         ("before-save", promoter.pid, [self.anchor]))
        self.assertFalse(self.old.exists())
        self.assertEqual(self.archived.read_bytes(), self.old_bytes)
        self.assertIsNone(promoter.poll())

        capturer = self.child("capture")
        probe = child_line(capturer)
        print(f"causal barriers {json.dumps({'promotion': barrier, 'capture': probe})}", flush=True)
        self.assertEqual((probe["event"], probe["pid"]), ("probe", capturer.pid))
        if not probe["obtained"]:
            send(promoter, "CONTINUE")
            promotion = complete(promoter)
        send(capturer, "CAPTURE")
        captured = complete(capturer)
        result = captured["result"]
        self.assertEqual((captured["event"], captured["fixture_extractions"], result["stored"],
                          result["decisions"], result["session_id"]), ("captured", 1, True, 1, SESSION))

        target = f"{self.day}-{PROJECT}-decision-juniper-acknowledgement-rule"
        path = self.vault / "Decisions" / f"{target}.md"
        self.assertIn(DESCRIPTION, path.read_text(encoding="utf-8"))
        session = m._read_frontmatter_file(path)["session"]
        session_path = self.vault / "Sessions" / f"{session}.md"
        self.assertEqual(m._read_frontmatter_file(session_path)["session_id"], SESSION)
        self.assertIn(f"[[{target}]]", session_path.read_text(encoding="utf-8"))
        self.assertIn(SESSION, m.load_processed())
        self.assertIn(DESCRIPTION, indexed_text(self.vault)[target])
        cache = m.load_embed_cache()
        self.assertIn(DESCRIPTION, cache[target]["desc"])
        print(f"capture published {target}: JSON + SQLite + processed; "
              f"{json.dumps(cache_witness(self.vault))}", flush=True)

        if probe["obtained"]:
            self.assertIsNone(promoter.poll())
            send(promoter, "CONTINUE")
            promotion = complete(promoter)

        self.assertEqual((promotion["event"], promotion["status"], promotion["lock_owner"]),
                         ("promoted", 0, ""))
        self.assertFalse(m._lock_file().exists())
        self.assertTrue(path.is_file() and session_path.is_file())
        self.assertEqual(self.archived.read_bytes(), self.old_bytes)
        self.assertIn(SESSION, m.load_processed())
        self.assertIn(DESCRIPTION, indexed_text(self.vault)[target])
        final_cache = m.load_embed_cache()
        print(f"final cache {json.dumps(cache_witness(self.vault))}; "
              f"projected SQL keys {sorted(indexed_text(self.vault))}", flush=True)
        self.assertEqual(set(final_cache), {self.anchor, target},
                         "F8: completed capture lost its JSON/WAL record while Markdown, SQLite, and ack survived")
        self.assertIn(DESCRIPTION, final_cache[target]["desc"])
        self.assertTrue(barrier["owns_lease"] and all(barrier["scan_owners"])
                        and barrier["scan_owners"] and not probe["obtained"],
                        "Promotion must own the writer lease before scanning and through retirement")

    def check_busy(self, entry: str):
        with self.lease():
            before = vault_snapshot(self.vault)
            lock = m._lock_file().read_bytes()
            child = self.child(entry)
            stdout, stderr = child.communicate(timeout=WAIT)
            print(f"child {child.pid} exit={child.returncode}\nstdout={stdout}\nstderr={stderr}", flush=True)
            self.assertEqual(child.returncode, 0)
            response = json.loads(stdout)
            self.assertEqual(vault_snapshot(self.vault), before,
                             f"{entry} wrote canonical or derived state while another process held the lease")
            self.assertEqual(m._lock_file().read_bytes(), lock)
            self.assertEqual(response["lock_owner"], lock.decode("ascii"))
            self.assertFalse(response["scan_owners"])
            self.assertTrue(response["event"] == "refused" or response.get("status", 0) != 0)
            self.assertRegex((response.get("detail", "") + " " + stderr).lower(), r"lock|lease|busy")

    def test_busy_api_preserves_the_other_writers_store(self):
        self.check_busy("busy-api")

    def test_busy_cli_preserves_the_other_writers_store(self):
        self.check_busy("busy-cli")

    def test_consolidation_keeps_its_own_lease_across_promotion(self):
        scan_owners = []
        promote_owners = []
        original_promote = principles.promote
        original_scan = principles._live_principle_candidates

        def observed_scan():
            scan_owners.append(m.holds_lock())
            return original_scan()

        def observed_promote(*args, **kwargs):
            promote_owners.append(m.holds_lock())
            result = original_promote(*args, **kwargs)
            promote_owners.append(m.holds_lock())
            return result

        with (patch.object(m, "acquire_lock", side_effect=lambda *a, **k: m.try_acquire_lock()) as acquire,
              patch.object(m, "release_lock", wraps=m.release_lock) as release,
              patch.object(m, "llm_available", return_value=False),
              patch.object(m, "generate_json") as generate,
              patch.object(principles, "promote", side_effect=observed_promote) as promote,
              patch.object(principles, "_live_principle_candidates", side_effect=observed_scan),
              patch.object(sys, "argv", ["consolidate_memory", "--apply"])):
            self.assertIs(consolidate_memory._principles, principles)
            consolidate_memory.main()
        promote.assert_called_once_with(apply=True)
        acquire.assert_called_once()
        release.assert_called_once()
        generate.assert_not_called()
        self.assertEqual(promote_owners, [True, True])
        self.assertEqual(scan_owners, [True])
        self.assertFalse(m._lock_file().exists())
        self.assertEqual(self.archived.read_bytes(), self.old_bytes)
        self.assertEqual(set(indexed_text(self.vault)), {self.anchor})

    def test_cli_reports_incomplete_cache_and_leaves_the_store_untouched(self):
        with self.lease():
            m.EMBED_CACHE.write_bytes(b"{incomplete")
        before = vault_snapshot(self.vault)
        escaped = None
        status = None
        with (patch.object(principles, "_live_principle_candidates") as scan,
              redirect_stderr(io.StringIO()) as errors):
            try:
                status = principles.main(["--apply"])
            except SystemExit as exc:
                status = exc.code
            except m.CacheWriteUnavailable as exc:
                escaped = exc
        scan.assert_not_called()
        self.assertEqual(vault_snapshot(self.vault), before)
        self.assertFalse(m._lock_file().exists())
        self.assertIsNone(escaped, "CLI must report incomplete cache via its failure status")
        self.assertEqual(status, 3)
        self.assertRegex(errors.getvalue().lower(), r"cache.*incomplete")

    def test_dry_run_keeps_canonical_and_derived_store(self):
        before = vault_snapshot(self.vault)
        with (patch.object(m, "acquire_lock", wraps=m.acquire_lock) as acquire,
              patch.object(m, "release_lock", wraps=m.release_lock) as release,
              patch.object(m, "generate_json") as generate,
              redirect_stdout(io.StringIO()) as output):
            self.assertEqual(principles.promote()["retired_stems"], [self.universal])
            self.assertEqual(principles.main(["--dry"]), 0)
        self.assertIn(self.universal, output.getvalue())
        acquire.assert_not_called()
        release.assert_not_called()
        generate.assert_not_called()
        self.assertEqual(vault_snapshot(self.vault), before)
        self.assertFalse(m._lock_file().exists())

    def test_exception_releases_only_the_lease_promotion_opened(self):
        class SourceError(Exception):
            pass

        def fail_source_read():
            self.assertTrue(m.holds_lock(), "Source read started without the writer lease")
            raise SourceError("fixture source read failed")

        before = vault_snapshot(self.vault)
        with (patch.object(principles, "_live_principle_candidates", side_effect=fail_source_read),
              patch.object(m, "acquire_lock", side_effect=lambda *a, **k: m.try_acquire_lock())):
            with self.subTest(entry="unowned"):
                with self.assertRaisesRegex(SourceError, "fixture source read failed"):
                    principles.promote(apply=True)
                self.assertFalse(m._lock_file().exists())
                with self.lease():
                    self.assertTrue(m.holds_lock())
            with self.subTest(entry="nested"), self.lease():
                with self.assertRaisesRegex(SourceError, "fixture source read failed"):
                    principles.promote(apply=True)
                self.assertTrue(m.holds_lock())
        self.assertEqual(vault_snapshot(self.vault), before)


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--f8-worker":
        worker(Path(sys.argv[2]), sys.argv[3], sys.argv[4])
    else:
        program = unittest.main(verbosity=2, exit=False)
        result = program.result
        raise SystemExit(not (result.wasSuccessful() and not result.skipped
                              and result.testsRun == EXPECTED_TEST_COUNT))
