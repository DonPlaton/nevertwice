"""Q13: temporary cache-read failure reaches real public entry points safely."""
from __future__ import annotations

import builtins
from contextlib import contextmanager, redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PRIVATE = "/fixture-private/cache-admission-canary"
QUERY = "Prevent corruption during transaction recovery"
TRANSCRIPT = "We fixed transaction recovery by writing the verified snapshot before updating its index."
SID = "cache-admission-session"
PRIMARY = b'{"test-row":{"ntype":"pattern","project":"test","title":"Test fixture"}}'
DENIED = []


def deny_external_effects(event, args):
    if event in {"socket.connect", "socket.getaddrinfo", "subprocess.Popen", "os.system", "os.startfile"}:
        DENIED.append(event)
        raise AssertionError("Offline mapping fixture attempted " + event)


sys.path[:0] = [str(HERE), str(ROOT)]
import _env_guard  # noqa: F401,E402 - before package import
import sandbox_guard  # noqa: E402

sys.addaudithook(deny_external_effects)
os.environ.update({
    "NEVERTWICE_PROJECT_ROOTS": str(ROOT),
    "NEVERTWICE_INJECT": "1",
    "NEVERTWICE_INJECT_BUDGET_CHARS": "2200",
    "NEVERTWICE_PROMPT_RECALL": "1",
    "NEVERTWICE_PROMPT_RECALL_MODE": "smart",
    "NEVERTWICE_PROMPT_RECALL_MIN_CHARS": "16",
    "NEVERTWICE_PROMPT_RECALL_MAX": "6",
    "NEVERTWICE_WRITE_DEDUP_SIM": "0",
    "NEVERTWICE_EXTRACT_MODE": "code",
    "NEVERTWICE_TELEMETRY_READONLY": "1",
    "NEVERTWICE_RERANK": "0",
    "NEVERTWICE_GIT_PUSH": "0",
    "NEVERTWICE_SWEEP_SETTLE_S": "120",
})
from nevertwice import api as API, memory_hook as M, memory_search as SEARCH  # noqa: E402

with redirect_stdout(sys.stdout):
    from nevertwice import mcp_server as MCP

PROJECT_DIR = ROOT / "nevertwice"


class PublicMapping(unittest.TestCase):
    def setUp(self):
        self.vault = Path(tempfile.mkdtemp(prefix="nw-public-mapping-vault-")).resolve()
        sandbox_guard.remove_at_exit(self.vault)
        M.PROJECTS_ROOT = self.vault / "transcripts"
        M.PROJECTS_ROOT.mkdir()
        M._rebase_vault(self.vault)
        sandbox_guard.verify_no_live_paths()
        self.prior = {"unrelated-acknowledged": {"transcript": "", "processed_at": M.datetime.now().isoformat()}}
        M.save_processed(self.prior)
        self.assertTrue(M.is_tracked_project(str(PROJECT_DIR)))
        for name in ("embed_text", "embedder_available", "llm_available", "generate_json"):
            blocker = patch.object(M, name, side_effect=AssertionError("Unexpected model boundary: " + name))
            observed = blocker.start()
            self.addCleanup(blocker.stop)
            self.addCleanup(observed.assert_not_called)

    @contextmanager
    def unavailable_primary(self):
        M.EMBED_CACHE.write_bytes(PRIMARY)
        opened = []
        original_open = Path.open

        def open_path(path, *args, **kwargs):
            mode = args[0] if args else kwargs.get("mode", "r")
            if path == M.EMBED_CACHE and mode in {"rb", "r", "rt"}:
                opened.append(M.holds_lock())
                raise PermissionError(13, "synthetic primary access denied", PRIVATE)
            return original_open(path, *args, **kwargs)

        with patch.object(Path, "open", open_path):
            yield opened

    @contextmanager
    def failed_capture(self, *, episodic=False):
        extraction = {
            "project_relevant": True, "session_summary": TRANSCRIPT,
            "patterns": [{"title": "Verified snapshot publication", "description": TRANSCRIPT}],
        }
        commits, cache_writes = [], []
        backup = M.EMBED_CACHE.with_suffix(".json.bak")
        cache_paths = {M.EMBED_CACHE, M._journal_path(), backup}
        native_replace = os.replace
        native_open = builtins.open

        def observe_replace(src, dst, *args, **kwargs):
            native_replace(src, dst, *args, **kwargs)
            if Path(dst) == M.PROCESSED_DB:
                commits.append(json.loads(M.PROCESSED_DB.read_bytes()))
            if Path(dst) in cache_paths:
                cache_writes.append(Path(dst))

        def observe_open(file, mode="r", *args, **kwargs):
            if isinstance(file, (str, Path)) and Path(file) in cache_paths and any(c in mode for c in "wax+"):
                cache_writes.append(Path(file))
            return native_open(file, mode, *args, **kwargs)

        with (
            self.unavailable_primary() as opened,
            patch.object(os, "replace", observe_replace),
            patch.object(builtins, "open", observe_open),
            patch.object(M, "llm_available", return_value=True) as available,
            patch.object(M, "generate_json", return_value=extraction) as generate,
            # Let the predecessor continue after misreading the inaccessible cache
            # as empty, so the test can observe any cache and watermark writes.
            patch.object(M, "embed_text", return_value=None) as embed,
            patch.object(M, "regen_graph_for_project") as regen_graph,
            patch.object(M, "git_autocommit") as git_snapshot,
        ):
            yield
        available.assert_called_once()
        generate.assert_called_once()
        self.assertTrue(list((self.vault / "Patterns").rglob("*.md")), "The capture must reach a real typed note")
        self.assertFalse(M._lock_file().exists())
        self.assertTrue(M.acquire_lock(timeout_s=0.05), "The real lease must be available after failure")
        M.release_lock()
        if episodic:
            self.assertFalse(list((self.vault / "Episodes").glob("*.md")),
                             "A failed cache admission must precede canonical episode publication")
        self.assertEqual(M.load_processed(), self.prior)
        self.assertTrue(all(published == self.prior for published in commits))
        self.assertEqual(cache_writes, [])
        self.assertEqual(M.EMBED_CACHE.read_bytes(), PRIMARY)
        self.assertFalse(M._journal_path().exists())
        self.assertFalse(backup.exists())
        self.assertEqual(opened, [True, True, True])
        embed.assert_not_called()
        regen_graph.assert_not_called()
        git_snapshot.assert_not_called()

    def cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with patch.object(sys, "argv", ["nevertwice-search", *args]), redirect_stdout(out), redirect_stderr(err):
            try:
                SEARCH.main()
            except SystemExit as exc:
                status = int(exc.code or 0)
            except RuntimeError as exc:
                status = f"unhandled {type(exc).__name__}"
            else:
                status = 0
        return status, out.getvalue(), err.getvalue()

    def mcp(self, name, arguments):
        request = {"jsonrpc": "2.0", "id": 14, "method": "tools/call",
                   "params": {"name": name, "arguments": arguments}}
        ping = {"jsonrpc": "2.0", "id": 15, "method": "ping"}
        stdin = io.StringIO(json.dumps(request) + "\n" + json.dumps(ping) + "\n")
        stdout, stderr = io.StringIO(), io.StringIO()
        with (
            patch.object(sys, "stdin", stdin),
            patch.object(MCP, "_REAL_STDOUT", stdout),
            redirect_stdout(stderr),
            redirect_stderr(stderr),
        ):
            MCP.main()
        first, second = map(json.loads, stdout.getvalue().splitlines())
        self.assertEqual((first["jsonrpc"], first["id"]), ("2.0", 14))
        self.assertEqual(second, {"jsonrpc": "2.0", "id": 15, "result": {}})
        result = first["result"]
        self.assertEqual(len(result["content"]), 1)
        self.assertEqual(result["content"][0]["type"], "text")
        return result["isError"], result["content"][0]["text"], stdout.getvalue()

    def hook(self, event, **fields):
        payload = {"hook_event_name": event, "cwd": str(PROJECT_DIR), "session_id": SID, **fields}
        out, err = io.StringIO(), io.StringIO()
        with patch.object(sys, "stdin", io.StringIO(json.dumps(payload))), redirect_stdout(out), redirect_stderr(err):
            M.main()
        return out.getvalue(), err.getvalue()

    def safe_retry(self, message):
        self.assertIn("temporarily unavailable", message.casefold())
        self.assertIn("retry", message.casefold())
        self.assertNotIn(PRIVATE, message)
        self.assertNotIn(str(self.vault), message)
        self.assertNotIn("synthetic primary access denied", message)
        self.assertNotIn(QUERY, message)
        self.assertNotIn(TRANSCRIPT, message)

    def test_api_recall_propagates_public_type(self):
        with self.unavailable_primary() as opened, self.assertRaises(RuntimeError) as caught:
            API.recall(QUERY, xrerank=False)
        self.assertEqual(opened, [False, False, False])
        self.assertIs(type(caught.exception), getattr(API, "CacheReadUnavailable", None))

    def test_mcp_search_reports_retryable_wire_error(self):
        with self.unavailable_primary() as opened:
            error, message, wire = self.mcp("memory_search", {"query": QUERY})
        self.assertIs(error, True)
        self.assertNotIn(PRIVATE, wire)
        self.assertNotIn(str(self.vault), wire)
        self.safe_retry(message)
        self.assertEqual(opened, [False, False, False])

    def test_cli_unavailable_json_and_text(self):
        for flags, expected_output in ((("--json",), "[]\n"), ((), "")):
            with self.subTest(flags=flags), self.unavailable_primary() as opened:
                status, stdout, stderr = self.cli(QUERY, *flags)
                self.assertEqual((status, stdout), (75, expected_output))
                self.assertNotIn("Traceback", stderr)
                self.safe_retry(stderr.rstrip().splitlines()[-1])
                self.assertEqual(opened, [False, False, False])

    def test_genuine_empty_preserves_api_mcp_and_cli(self):
        self.assertEqual(API.recall(" "), [])
        self.assertEqual(API.recall(QUERY, xrerank=False), [])
        error, message, _ = self.mcp("memory_search", {"query": QUERY})
        self.assertIs(error, False)
        self.assertIn("empty", message.casefold())
        self.assertEqual(self.cli(QUERY, "--json")[:2], (1, "[]\n"))
        self.assertEqual(self.cli(QUERY, "no-match-project", "--json")[:2], (0, "[]\n"))

    def test_read_hooks_log_omit_and_do_not_advance_prompt_state(self):
        state_path = M._prompt_recall_state_path(SID)
        old_state = b'{"injected":["already-delivered"],"count":1}'
        state_path.parent.mkdir()
        state_path.write_bytes(old_state)
        for event, expected_log in (("SessionStart", "additionalContext failed"),
                                    ("UserPromptSubmit", "prompt recall failed")):
            with self.subTest(event=event), self.unavailable_primary() as opened:
                stdout, stderr = self.hook(event, prompt=QUERY)
                print(json.dumps({"hook": event, "failed_primary_opens": len(opened)}), flush=True)
                self.assertTrue(opened, "The ordinary hook must reach cache admission")
                self.assertLessEqual(len(opened), 6, "Cold hook exceeded index check plus fallback admission")
                self.assertFalse(any(opened), "Read hooks must not take the writer lease here")
                self.assertEqual(stdout, "")
                self.assertIn(expected_log, stderr)
                self.assertEqual(state_path.read_bytes(), old_state)

    def test_api_capture_releases_lease_and_never_commits_failed_read(self):
        self.capture_api()

    def capture_api(self, *, episodic=False):
        failure = None
        with self.failed_capture(episodic=episodic):
            try:
                API.capture_session(TRANSCRIPT, project="cache-probe", session_id=SID, cwd=str(PROJECT_DIR))
            except RuntimeError as exc:
                failure = exc
        self.assertIsInstance(failure, RuntimeError)
        self.assertIs(type(failure), getattr(API, "CacheReadUnavailable", None))

    def test_all_domain_capture_stops_before_publishing_canonical_episodes(self):
        with patch.dict(os.environ, {"NEVERTWICE_EXTRACT_MODE": "all", "NEVERTWICE_EPISODIC_INDEX": "1"}):
            self.capture_api(episodic=True)

    def test_mcp_ingest_keeps_capture_invariants_and_maps_safely(self):
        with self.failed_capture():
            error, message, wire = self.mcp("memory_ingest", {"project": "cache-probe", "text": TRANSCRIPT})
        self.assertIs(error, True)
        self.assertNotIn(PRIVATE, wire)
        self.assertNotIn(str(self.vault), wire)
        self.safe_retry(message)

    def test_session_end_does_not_retry_eligible_same_session(self):
        transcript = M.PROJECTS_ROOT / f"{SID}.jsonl"
        entry = {"type": "user", "cwd": str(PROJECT_DIR), "timestamp": "2025-01-03T12:00:00Z",
                 "message": {"role": "user", "content": TRANSCRIPT}}
        transcript.write_text(json.dumps(entry) + "\n", encoding="utf-8")
        settled = time.time() - 300
        os.utime(transcript, (settled, settled))
        self.assertTrue(M.has_unprocessed(self.prior), "The transcript must otherwise be a sweep candidate")
        self.assertEqual(M.read_session_meta(str(transcript))["cwd"], str(PROJECT_DIR))
        with self.failed_capture():
            stdout, stderr = self.hook("SessionEnd", transcript_path=str(transcript))
        self.assertEqual(stdout, "")
        self.assertIn("un-marking", stderr)


if __name__ == "__main__":
    sandbox_guard.verify()
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(PublicMapping)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if DENIED:
        raise AssertionError(f"Blocked external effects: {DENIED}")
    sys.exit(0 if result.wasSuccessful() and result.testsRun == 9 and not result.skipped else 1)
