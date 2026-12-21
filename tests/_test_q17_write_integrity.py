"""Q17: never report searchable writes when their durable cache record is missing."""
from pathlib import Path
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
import sys
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import _env_guard  # noqa: F401,E402 - isolate before engine import
import _test_q13_sqlite_concurrency as fixtures  # noqa: E402
from _test_q13_sqlite_concurrency import api, m  # noqa: E402
from nevertwice import remember as remember_cli  # noqa: E402
with redirect_stdout(sys.stdout):
    from nevertwice import mcp_server as mcp  # noqa: E402


class CacheWriteIntegrity(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.SQLiteCacheConcurrency()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)

    def storage_bytes(self):
        primary = m.EMBED_CACHE
        backup = primary.with_name(primary.name + ".bak")
        return primary.read_bytes(), backup.read_bytes(), m._journal_path().read_bytes()

    def put_under_lock(self, stem):
        self.assertTrue(m.acquire_lock(timeout_s=3))
        try:
            cache = m.load_embed_cache()
            entry = {"project": fixtures.PROJECT, "desc": "Q17 durable search record"}
            cache[stem] = entry
            return m.save_embed_cache(cache, put={stem: entry})
        finally:
            m.release_lock()

    def test_invalid_primary_with_backup_must_not_acknowledge_journal_append(self):
        primary = m.EMBED_CACHE
        backup = primary.with_name(primary.name + ".bak")
        self.assertIsInstance(json.loads(backup.read_text(encoding="utf8")), dict)
        primary.write_bytes(b"intentionally malformed primary")
        header = {"journal": 1, "base": m._snapshot_base()}
        journal = (json.dumps(header) + "\n").encode()
        journal += b'{"put":"earlier","rec":{"project":"nevertwice"}}\n'
        m._journal_path().write_bytes(journal)
        m._forget_memo()
        before = self.storage_bytes()
        saved = self.put_under_lock("q17-backup-ack")
        self.assertFalse(saved, "A record that cold reads cannot replay must not be acknowledged")
        self.assertEqual(self.storage_bytes(), before, "Recovery must preserve snapshot and journal evidence")
        m._forget_memo()
        self.assertNotIn("q17-backup-ack", m.load_embed_cache())
        self.assertFalse(m._lock_file().exists())

    def test_invalid_middle_line_must_not_acknowledge_later_append(self):
        header = {"journal": 1, "base": m._snapshot_base()}
        journal = (json.dumps(header) + "\n").encode()
        journal += b'{"put":"valid-before","rec":{"project":"nevertwice"}}\n'
        journal += b'{invalid-json}\n'
        journal += b'{"put":"unreplayed-after","rec":{"project":"nevertwice"}}\n'
        m._journal_path().write_bytes(journal)
        m._forget_memo()
        before = self.storage_bytes()
        saved = self.put_under_lock("q17-after-invalid-middle")
        self.assertFalse(saved, "A write after an unreplayable journal line must not be acknowledged")
        self.assertEqual(self.storage_bytes(), before, "The damaged journal must remain byte-identical")
        m._forget_memo()
        self.assertNotIn("q17-after-invalid-middle", m.load_embed_cache())
        self.assertFalse(m._lock_file().exists())

    def test_invalid_primary_without_journal_must_not_acknowledge_new_journal(self):
        primary = m.EMBED_CACHE
        backup = primary.with_name(primary.name + ".bak")
        self.assertIsInstance(json.loads(backup.read_text(encoding="utf8")), dict)
        primary.write_bytes(b"intentionally malformed primary")
        m._journal_path().unlink()
        m._forget_memo()
        before = primary.read_bytes(), backup.read_bytes()
        saved = self.put_under_lock("q17-backup-no-journal")
        self.assertFalse(saved, "A journal attached to an unreadable snapshot cannot be acknowledged")
        self.assertEqual((primary.read_bytes(), backup.read_bytes()), before)
        self.assertFalse(m._journal_path().exists(), "Rejecting a bad generation must not create a journal")
        self.assertFalse(m._lock_file().exists())

    def test_rebuild_preserves_existing_sqlite_when_primary_is_corrupt(self):
        previous_index = fixtures.indexed_descriptions()
        primary = m.EMBED_CACHE
        backup = primary.with_name(primary.name + ".bak")
        self.assertIsInstance(json.loads(backup.read_text(encoding="utf8")), dict)
        primary.write_bytes(b"intentionally malformed primary")
        header = {"journal": 1, "base": m._snapshot_base()}
        m._journal_path().write_text(json.dumps(header) + "\n", encoding="utf8")
        m._forget_memo()
        before = self.storage_bytes()
        with self.assertRaises(RuntimeError):
            fixtures.index.build()
        self.assertEqual(fixtures.indexed_descriptions(), previous_index,
                         "An incomplete backup must not replace the existing index")
        self.assertEqual(self.storage_bytes(), before)
        self.assertFalse(m._lock_file().exists())

    def test_rebuild_preserves_existing_sqlite_when_journal_is_incomplete(self):
        previous_index = fixtures.indexed_descriptions()
        header = {"journal": 1, "base": m._snapshot_base()}
        journal = (json.dumps(header) + "\n").encode()
        journal += b'{invalid-json}\n'
        journal += b'{"put":"unreplayed-after","rec":{"project":"nevertwice"}}\n'
        m._journal_path().write_bytes(journal)
        m._forget_memo()
        before = self.storage_bytes()
        with self.assertRaises(RuntimeError):
            fixtures.index.build()
        self.assertEqual(fixtures.indexed_descriptions(), previous_index,
                         "A partial journal must not replace the existing index")
        self.assertEqual(self.storage_bytes(), before)
        self.assertFalse(m._lock_file().exists())

    def test_torn_tail_remains_recoverable_and_new_write_is_cold_visible(self):
        with m._journal_path().open("ab") as stream:
            stream.write(b'{"put":"incomplete"')
        m._forget_memo()
        self.assertTrue(self.put_under_lock("q17-after-torn-tail"))
        m._forget_memo()
        self.assertIn("q17-after-torn-tail", m.load_embed_cache())
        self.assertFalse(m._lock_file().exists())

    def test_restored_good_generation_is_not_permanently_blocked(self):
        journal = m._journal_path()
        original = journal.read_bytes()
        header = {"journal": 1, "base": m._snapshot_base()}
        journal.write_bytes((json.dumps(header) + "\n{invalid-json}\n").encode())
        m._forget_memo()
        m.load_embed_cache()  # Observe the damaged generation before its replacement.
        self.assertTrue(m.acquire_lock(timeout_s=3))
        try:
            journal.write_bytes(original)  # An explicitly restored, previously verified copy.
            cache = m.load_embed_cache()
            entry = {"project": fixtures.PROJECT, "desc": "Restored generation accepted"}
            cache["q17-restored"] = entry
            self.assertTrue(m.save_embed_cache(cache, put={"q17-restored": entry}))
        finally:
            m.release_lock()
        m._forget_memo()
        self.assertIn("q17-restored", m.load_embed_cache())
        for stem in self.fixture.rows:
            self.assertIn(stem, m.load_embed_cache())
        self.assertFalse(m._lock_file().exists())

    def test_api_does_not_report_success_after_journal_append_failure(self):
        before = self.storage_bytes()
        before_notes = set((m.VAULT / "Patterns").glob("*.md"))
        def fail_append(*args, **kwargs):
            raise OSError("Synthetic Q17 journal append failure")
        with patch.object(m, "_journal_append", fail_append), patch.object(m, "git_autocommit"):
            with self.assertRaises(RuntimeError) as caught:
                api.remember("willowledger Q17", project=fixtures.PROJECT,
                             description="Stored in the local runbook.", embed=False)
        message = str(caught.exception).lower()
        self.assertRegex(message, r"search|index")
        self.assertRegex(message, r"saved|written|persist")
        new_notes = set((m.VAULT / "Patterns").glob("*.md")) - before_notes
        self.assertEqual(len(new_notes), 1, "The already saved canonical note must be preserved")
        self.assertEqual(self.storage_bytes(), before)
        self.assertFalse(m._lock_file().exists())
        self.assertEqual(fixtures.NETWORK_ATTEMPTS, [])

    def test_partial_append_failure_preserves_prior_journal_and_canonical_note(self):
        journal = m._journal_path()
        original = journal.read_bytes()
        prior_notes = set((m.VAULT / "Patterns").glob("*.md"))
        prior_index = fixtures.indexed_descriptions()
        tail = b'{"put":"q17-incomplete"'
        def tear_append(*args, **kwargs):
            with journal.open("ab") as stream:
                stream.write(tail)
                stream.flush()
                os.fsync(stream.fileno())
            raise OSError("Synthetic interrupted journal append")
        with patch.object(m, "_journal_append", tear_append), patch.object(m, "git_autocommit"):
            with self.assertRaises(RuntimeError):
                api.remember("willowledger torn Q17", project=fixtures.PROJECT,
                             description="A saved runbook detail.", embed=False)
        self.assertEqual(journal.read_bytes(), original + tail)
        self.assertEqual(len(set((m.VAULT / "Patterns").glob("*.md")) - prior_notes), 1)
        self.assertEqual(fixtures.indexed_descriptions(), prior_index)
        m._forget_memo()
        cold = m.load_embed_cache()
        self.assertTrue(set(self.fixture.rows).issubset(cold))
        self.assertFalse(m._lock_file().exists())
        self.assertEqual(fixtures.NETWORK_ATTEMPTS, [])

    def test_failed_cache_save_preserves_existing_embedding_space_metadata(self):
        prior_prefixed = not (m.EMBED_PROVIDER == "ollama" and m.EMBED_USE_PREFIX)
        m.save_embed_meta({"model": "q17-old-embedding-space", "prefixed": prior_prefixed,
                           "sentinel": "original-metadata"})
        meta = m.EMBED_META
        backup = meta.with_name(meta.name + ".bak")
        before_meta = meta.read_bytes(), backup.read_bytes()
        before_cache = self.storage_bytes()
        with (patch.object(m, "embed_cache_usable", return_value=False),
              patch.object(m, "embed_text", return_value=[0.25, 0.5]),
              patch.object(m, "save_embed_cache", return_value=False) as failed_save,
              patch.object(m, "git_autocommit")):
            try:
                api.remember("willowledger metadata Q17", project=fixtures.PROJECT,
                             description="A saved runbook detail.", embed=True)
            except RuntimeError:
                pass
        failed_save.assert_called_once()
        self.assertEqual((meta.read_bytes(), backup.read_bytes()), before_meta,
                         "Failed publication must not relabel existing cached vectors")
        self.assertEqual(self.storage_bytes(), before_cache)
        self.assertFalse(m._lock_file().exists())
        self.assertEqual(fixtures.NETWORK_ATTEMPTS, [])

    def test_cli_does_not_claim_lexical_search_after_journal_failure(self):
        args = SimpleNamespace(title="willowledger cli Q17", project=fixtures.PROJECT,
                               type="pattern", desc="A saved runbook detail.",
                               prevention="", tags="", supersedes="")
        out, err = io.StringIO(), io.StringIO()
        def fail_append(*args, **kwargs):
            raise OSError("Synthetic Q17 journal append failure")
        with (patch.object(m, "_journal_append", fail_append),
              patch.object(m, "embed_cache_usable", return_value=True),
              patch.object(m, "embed_text", return_value=None),
              patch.object(m, "git_autocommit"), redirect_stdout(out), redirect_stderr(err)):
            result = remember_cli.do_remember(args)
        self.assertNotEqual(result, 0, "A failed search publication cannot be CLI success")
        self.assertNotIn("lexically searchable now", out.getvalue().lower())
        self.assertRegex(err.getvalue().lower(), r"search|index")
        self.assertFalse(m._lock_file().exists())
        self.assertEqual(fixtures.NETWORK_ATTEMPTS, [])

    def test_session_capture_failure_does_not_mark_transcript_processed(self):
        sid = "q17-capture-failed-journal"
        extraction = {
            "project_relevant": True,
            "session_summary": "The willowledger configuration is documented in the runbook.",
            "patterns": [{"title": "Willowledger recovery invariant",
                          "description": "Keep the verified runbook entry."}],
        }
        calls = []
        def fail_append(*args, **kwargs):
            calls.append("append")
            raise OSError("Synthetic Q17 journal append failure")
        with (patch.object(m, "llm_available", return_value=True),
              patch.object(m, "generate_json", return_value=extraction) as generate,
              patch.object(m, "_journal_append", fail_append),
              patch.object(m, "embed_cache_usable", return_value=True),
              patch.object(m, "embed_text", return_value=None),
              patch.object(m, "git_autocommit")):
            with self.assertRaises(RuntimeError):
                api.capture_session("We fixed willowledger and wrote the recovery runbook.",
                                    project=fixtures.PROJECT, session_id=sid,
                                    cwd=str(fixtures.PROJECT_DIR))
        self.assertEqual(calls, ["append"], "Capture must reach the injected write failure")
        self.assertEqual(generate.call_count, 1, "Do not automatically repeat extraction")
        self.assertNotIn(sid, m.load_processed(), "A partial capture must not advance its watermark")
        self.assertFalse(m._lock_file().exists())
        self.assertEqual(fixtures.NETWORK_ATTEMPTS, [])

    def test_mcp_remember_reports_failure_without_claiming_searchability(self):
        # MCP currently imports its remember entry point as a flat module. Bind
        # that actual engine to the same disposable vault and inject at its seam.
        flat = mcp._remember.m
        self.assertIs(mcp._remember.api.m, flat)
        flat.PROJECTS_ROOT = m.PROJECTS_ROOT
        flat._rebase_vault(m.VAULT)
        def fail_append(*args, **kwargs):
            raise OSError("Synthetic Q17 journal append failure")
        with (patch.object(flat, "_journal_append", fail_append),
              patch.object(flat, "embed_cache_usable", return_value=True),
              patch.object(flat, "embed_text", return_value=None),
              patch.object(flat, "git_autocommit")):
            message, is_error = mcp._tool_memory_remember({
                "title": "willowledger mcp Q17", "project": fixtures.PROJECT,
                "description": "A saved runbook detail."})
        self.assertTrue(is_error, "MCP must report the failed search publication")
        self.assertNotIn("lexically searchable now", message.lower())
        self.assertRegex(message.lower(), r"search|index")
        self.assertNotIn(str(m.VAULT), message, "MCP must not expose the private vault path")
        self.assertFalse(m._lock_file().exists())
        self.assertEqual(fixtures.NETWORK_ATTEMPTS, [])

    def test_mcp_ingest_reports_partial_failure_without_private_data(self):
        self.assertIs(mcp._api.m, m)
        transcript = "We fixed willowledger and wrote the recovery runbook."
        extraction = {"project_relevant": True, "session_summary": "Recovery runbook.",
                      "patterns": [{"title": "Willowledger MCP ingest invariant",
                                    "description": "Keep the verified runbook entry."}]}
        calls = []
        def fail_append(*args, **kwargs):
            calls.append("append")
            raise OSError("Synthetic Q17 journal append failure")
        with (patch.object(m, "llm_available", return_value=True),
              patch.object(m, "generate_json", return_value=extraction) as generate,
              patch.object(m, "_journal_append", fail_append),
              patch.object(m, "embed_cache_usable", return_value=True),
              patch.object(m, "embed_text", return_value=None),
              patch.object(m, "git_autocommit")):
            message, is_error = mcp._tool_memory_ingest({"project": fixtures.PROJECT,
                                                         "text": transcript})
        self.assertEqual(calls, ["append"])
        self.assertEqual(generate.call_count, 1)
        self.assertTrue(is_error, "MCP ingest must report the failed search publication")
        self.assertNotIn("ingested into", message.lower())
        self.assertNotIn(str(m.VAULT), message)
        self.assertNotIn(transcript, message)
        self.assertFalse(m._lock_file().exists())
        self.assertEqual(fixtures.NETWORK_ATTEMPTS, [])

    def test_hook_stops_automatic_sweep_after_search_publication_failure(self):
        sid = "q17-hook-failed-journal"
        extraction = {
            "project_relevant": True,
            "session_summary": "The willowledger configuration is documented in the runbook.",
            "patterns": [{"title": "Willowledger hook recovery invariant",
                          "description": "Keep the verified runbook entry."}],
        }
        payload = {"hook_event_name": "SessionEnd", "session_id": sid,
                   "cwd": str(fixtures.PROJECT_DIR), "project": fixtures.PROJECT,
                   "transcript_text": "We fixed willowledger and wrote the recovery runbook."}
        calls, out, err = [], io.StringIO(), io.StringIO()
        def fail_append(*args, **kwargs):
            calls.append("append")
            raise OSError("Synthetic Q17 journal append failure")
        with (patch.object(sys, "stdin", io.StringIO(json.dumps(payload))),
              redirect_stdout(out), redirect_stderr(err),
              patch.object(m, "llm_available", return_value=True),
              patch.object(m, "generate_json", return_value=extraction) as generate,
              patch.object(m, "_journal_append", fail_append),
              patch.object(m, "embed_cache_usable", return_value=True),
              patch.object(m, "embed_text", return_value=None),
              patch.object(m, "git_autocommit"),
              patch.object(m, "sweep_unprocessed", return_value=0) as sweep):
            m.main()
        self.assertEqual(calls, ["append"], "The hook must encounter the intended failure")
        self.assertEqual(generate.call_count, 1, "Failure must not cause another extraction")
        sweep.assert_not_called()
        self.assertNotIn(sid, m.load_processed())
        self.assertEqual(out.getvalue(), "", "The hook must leave the editor free to continue")
        self.assertFalse(m._lock_file().exists())
        self.assertEqual(fixtures.NETWORK_ATTEMPTS, [])

    def test_sweep_stops_before_extracting_the_next_session_after_write_failure(self):
        sessions = ("q17-sweep-first", "q17-sweep-second")
        entry = {"type": "user", "cwd": str(fixtures.PROJECT_DIR),
                 "timestamp": "2025-01-03T12:00:00Z",
                 "message": {"role": "user", "content":
                             "We fixed willowledger and wrote the recovery runbook."}}
        for position, sid in enumerate(sessions):
            transcript = m.PROJECTS_ROOT / (sid + ".jsonl")
            transcript.write_text(json.dumps(entry) + "\n", encoding="utf8")
            stamp = time.time() - 600 + position
            os.utime(transcript, (stamp, stamp))
        extraction = {"project_relevant": True, "session_summary": "Recovery runbook.",
                      "patterns": [{"title": "Willowledger sweep invariant",
                                    "description": "Keep the verified runbook entry."}]}
        calls = []
        def fail_append(*args, **kwargs):
            calls.append("append")
            raise OSError("Synthetic Q17 journal append failure")
        self.assertTrue(m.acquire_lock(timeout_s=3))
        try:
            db = m.load_processed()
            with (patch.object(m, "generate_json", return_value=extraction) as generate,
                  patch.object(m, "_journal_append", fail_append),
                  patch.object(m, "embed_cache_usable", return_value=True),
                  patch.object(m, "embed_text", return_value=None),
                  patch.object(m, "git_autocommit")):
                try:
                    m.sweep_unprocessed(db, max_n=25)
                except RuntimeError:
                    pass  # A reported failure is also an acceptable stop.
            self.assertEqual(calls, ["append"], "Sweep must stop after the first failed publication")
            self.assertEqual(generate.call_count, 1, "A broken store must not consume more extractions")
            self.assertNotIn(sessions[0], m.load_processed())
            self.assertNotIn(sessions[1], m.load_processed())
        finally:
            m.release_lock()
        self.assertFalse(m._lock_file().exists())
        self.assertEqual(fixtures.NETWORK_ATTEMPTS, [])


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(CacheWriteIntegrity)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if result.wasSuccessful() and result.testsRun == 16 and not result.skipped else 1)
