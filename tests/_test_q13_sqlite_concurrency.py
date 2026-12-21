"""Rebuild the ready SQLite index while a separate writer publishes cache records."""
from __future__ import annotations

from contextlib import contextmanager, redirect_stdout
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PREFIX = "nw-q13-sqlite-"
PROJECT = "nevertwice"
PROJECT_DIR = ROOT / PROJECT
MARKERS = ("birchledger", "cedarledger", "firledger", "pineledger", "spruceledger")
NETWORK_ATTEMPTS = []
sys.path[:0] = [str(HERE), str(ROOT)]
import _env_guard  # noqa: F401,E402 - isolate before engine import
import sandbox_guard  # noqa: E402


def deny_network(event, args):
    if event in {"socket.connect", "socket.getaddrinfo"}:
        NETWORK_ATTEMPTS.append(event)
        raise AssertionError(f"SQLite integration test attempted {event}")


sys.addaudithook(deny_network)
os.environ.update({
    "NEVERTWICE_PROJECT_ROOTS": str(ROOT),
    "NEVERTWICE_INJECT": "1",
    "NEVERTWICE_INJECT_BUDGET_CHARS": "2200",
    "NEVERTWICE_PROMPT_RECALL": "1",
    "NEVERTWICE_PROMPT_RECALL_MODE": "smart",
    "NEVERTWICE_PROMPT_RECALL_MIN_CHARS": "16",
    "NEVERTWICE_PROMPT_RECALL_MAX": "6",
    "NEVERTWICE_TELEMETRY_READONLY": "1",
    "NEVERTWICE_WRITE_DEDUP_SIM": "0",
})
from nevertwice import api, index_sqlite as index, memory_hook as m  # noqa: E402


def bind_vault(vault):
    if (vault.parent != Path(tempfile.gettempdir()).resolve() or not vault.name.startswith(PREFIX)
            or vault.resolve() != vault or not (vault / "transcripts").is_dir()):
        raise ValueError("Expected an owned test vault")
    m.PROJECTS_ROOT = vault / "transcripts"
    m._rebase_vault(vault)
    sandbox_guard.verify_no_live_paths()


def indexed_descriptions():
    return {stem: record["desc"] for stem, record in index.iter_candidates(PROJECT)}


def remember(marker):
    description = f"The {marker} configuration is recorded in the recovery runbook."
    with patch.object(m, "git_autocommit"):
        stem = api.remember(f"{marker} configuration", project=PROJECT,
                            description=description, embed=False)
    assert stem and (m.VAULT / "Patterns" / f"{stem}.md").is_file(), "Writer did not publish its note"
    assert not m._lock_file().exists(), "Writer left its vault lock behind"
    assert indexed_descriptions()[stem] == description, "Writer did not publish its SQLite record"
    assert not NETWORK_ATTEMPTS, NETWORK_ATTEMPTS
    return stem, description


@contextmanager
def after_journal_read(callback):
    journal = m._journal_path()
    real_open = Path.open

    class ObservedRead:
        def __init__(self, stream):
            self.stream = stream
            self.read_bytes = None

        def __enter__(self):
            self.stream.__enter__()
            return self

        def __getattr__(self, name):
            return getattr(self.stream, name)

        def read(self, size=-1):
            value = self.stream.read(size)
            if size == -1:
                self.read_bytes = value
            return value

        def __exit__(self, kind, value, traceback):
            self.stream.__exit__(kind, value, traceback)
            if kind is None and self.read_bytes is not None:
                callback(self.read_bytes)

    def open_path(path, mode="r", *args, **kwargs):
        stream = real_open(path, mode, *args, **kwargs)
        return ObservedRead(stream) if path == journal and mode == "rb" else stream

    with patch.object(Path, "open", open_path):
        yield


class SQLiteCacheConcurrency(unittest.TestCase):
    def setUp(self):
        self.vault = Path(tempfile.mkdtemp(prefix=PREFIX)).resolve()
        sandbox_guard.remove_at_exit(self.vault)
        (self.vault / "transcripts").mkdir()
        bind_vault(self.vault)
        m.save_processed({})
        self.rows = dict(remember(marker) for marker in MARKERS[:2])
        self.journal = m._journal_path()
        self.assertTrue(self.journal.is_file(), "Fixture requires real journal records")
        self.assertTrue(m.scale_index_ready(), "Fixture requires a ready SQLite index")
        self.assertEqual(indexed_descriptions(), self.rows)

    def tearDown(self):
        self.assertEqual(NETWORK_ATTEMPTS, [])

    def append(self, marker):
        cmd = [sys.executable, "-B", "-X", "utf8", str(Path(__file__).resolve()),
               "--writer", str(self.vault), marker]
        process = subprocess.run(cmd, cwd=ROOT, capture_output=True, encoding="utf-8", timeout=30)
        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        receipt = json.loads(process.stdout)
        stem, desc = receipt["row"]
        self.assertIn(marker, desc)
        self.rows[stem] = desc
        self.assertEqual(indexed_descriptions(), self.rows, "Acknowledged SQLite rows must be visible")
        return receipt

    def assert_storage(self, receipt):
        self.assertEqual(sha256(self.journal.read_bytes()).hexdigest(), receipt["journal_sha256"])
        self.assertEqual(list(self.vault.glob(self.journal.name + ".stale-*")), [])
        m._forget_memo()
        self.assertEqual({stem: row["desc"] for stem, row in m.load_embed_cache().items()}, self.rows)

    def assert_ready_prompt(self, marker):
        self.assertTrue(m.scale_index_ready())
        self.assertTrue(m.is_tracked_project(str(PROJECT_DIR)))
        self.assertEqual(m.derive_project_from_cwd(str(PROJECT_DIR)), PROJECT)
        payload = {"hook_event_name": "UserPromptSubmit", "cwd": str(PROJECT_DIR),
                   "session_id": "q13-sqlite-ready",
                   "prompt": f"Where can I find the {marker} configuration?"}
        cache_paths = {m.EMBED_CACHE, m.EMBED_CACHE.with_suffix(".json.bak"), self.journal}
        attempts = []
        real_open = Path.open

        def forbid_cache_read(path, *args, **kwargs):
            if path in cache_paths:
                attempts.append(path.name)
                raise AssertionError("Ready prompt hook opened an embedding cache file")
            return real_open(path, *args, **kwargs)

        output = io.StringIO()
        with (
            patch.object(sys, "stdin", io.StringIO(json.dumps(payload))),
            patch.object(Path, "open", forbid_cache_read),
            patch.object(index, "read_packed_scope", wraps=index.read_packed_scope) as read_index,
            patch.object(m, "embedder_available", return_value=False),
            patch.object(m, "embed_text", side_effect=AssertionError("Unexpected embed")) as embed,
            patch.object(m, "generate_json", side_effect=AssertionError("Unexpected generation")) as generate,
            redirect_stdout(output),
        ):
            m.main()
        self.assertEqual(attempts, [])
        self.assertGreater(read_index.call_count, 0)
        embed.assert_not_called()
        generate.assert_not_called()
        data = json.loads(output.getvalue())["hookSpecificOutput"]
        self.assertEqual(data["hookEventName"], "UserPromptSubmit")
        self.assertIn(f"{marker} configuration is recorded in the recovery runbook", data["additionalContext"])
        self.assertLessEqual(len(data["additionalContext"]), 2200)

    def test_rebuild_includes_writer_acknowledged_during_old_journal_read(self):
        old_journal = self.journal.read_bytes()
        receipts = []

        def append_at_cut(raw):
            if not receipts:
                self.assertEqual(raw, old_journal)
                receipts.append(self.append(MARKERS[2]))

        m._forget_memo()
        with after_journal_read(append_at_cut):
            count = index.build()
        self.assertEqual(len(receipts), 1, "An old journal read must schedule the writer")
        self.assert_storage(receipts[0])
        self.assertEqual((count, indexed_descriptions()), (len(self.rows), self.rows),
                         "Rebuild republished a stale view over an acknowledged SQLite record")
        self.assert_ready_prompt(MARKERS[2])

    def test_exhausted_rebuild_keeps_acknowledged_sqlite_rows_and_recovers(self):
        receipts = []
        prior_journal_sha = sha256(self.journal.read_bytes()).hexdigest()

        def append_at_every_cut(raw):
            index_of_append = len(receipts)
            self.assertLess(index_of_append, 3, "The cache reader exceeded three attempts")
            prior = receipts[-1]["journal_sha256"] if receipts else prior_journal_sha
            self.assertEqual(sha256(raw).hexdigest(), prior)
            receipts.append(self.append(MARKERS[2 + index_of_append]))

        m._forget_memo()
        built = None
        error = None
        with after_journal_read(append_at_every_cut):
            try:
                built = index.build()
            except RuntimeError as exc:
                error = exc
        self.assertTrue(receipts, "The rebuild must read the actual journal")
        self.assert_storage(receipts[-1])
        self.assertIsNone(built, "Unstable cache produced an apparent successful rebuild")
        self.assertEqual(len(receipts), 3)
        self.assertIs(type(error), getattr(api, "CacheReadUnavailable", None))
        self.assertTrue(m.scale_index_ready())
        self.assertEqual(indexed_descriptions(), self.rows,
                         "Failed rebuild disturbed the last ready index")
        self.assertEqual(index.build(), len(self.rows))
        self.assertEqual(indexed_descriptions(), self.rows)
        self.assert_ready_prompt(MARKERS[-1])

    def test_ready_prompt_reads_committed_sqlite_rows_without_opening_cache(self):
        self.assert_ready_prompt(MARKERS[1])


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "--writer":
        bind_vault(Path(sys.argv[2]))
        assert sys.argv[3] in MARKERS[2:]
        row = remember(sys.argv[3])
        print(json.dumps({"row": row, "journal_sha256": sha256(m._journal_path().read_bytes()).hexdigest()}))
    else:
        unittest.main(verbosity=2)
