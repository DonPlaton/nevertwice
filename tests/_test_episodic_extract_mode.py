"""D1: explicit offline 0-LLM NEVERTWICE_EXTRACT_MODE=episodic contract.

Hermetic and offline: uses temporary sandboxes via make_sandbox and disables
live telemetry mutations. The LLM generator is rigged to fail the test if called.
"""
from __future__ import annotations

import io
import os
import sys
import tempfile
import unittest
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(HERE), str(ROOT)]
import _env_guard  # noqa: F401,E402
from _sandbox import make_sandbox  # noqa: E402
from nevertwice import (  # noqa: E402
    api,
    episodic,
    episodic_store,
    ingest,
    memory_hook as m,
    memory_search as search,
    modes,
    process_now,
    watch,
)

PROJECT = "ep_mode_demo"
SECRET = "sk-" + "z" * 40


def _fail_llm(*args, **kwargs):
    raise AssertionError("episodic mode called LLM")


def _no_embed(*args, **kwargs):
    raise AssertionError("embed=False called embed_text")


class EpisodicExtractMode(unittest.TestCase):
    def setUp(self):
        self.vault = make_sandbox(m, offline=True)
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.dict(os.environ, {
            "NEVERTWICE_EXTRACT_MODE": "episodic",
            "NEVERTWICE_EPISODIC_INDEX": "1",
            "NEVERTWICE_TELEMETRY_READONLY": "1",
        }))
        self.stack.enter_context(patch.object(m, "git_autocommit"))
        self.stack.enter_context(patch.object(m, "generate_json", side_effect=_fail_llm))
        self.stack.enter_context(patch.object(m, "llm_available", return_value=False))

    # ── 1. modes.py contract ────────────────────────────────────────────────

    def test_modes_exports_and_resolution(self):
        self.assertIn("episodic", modes.VALID_MODES)
        self.assertEqual(modes.resolve_mode("episodic", "def f(): pass"), "episodic")
        self.assertEqual(modes.mode_prompt_rubric("episodic"), "")
        self.assertTrue(modes.is_episodic_mode("episodic"))
        self.assertFalse(modes.is_episodic_mode("auto"))
        self.assertNotEqual(modes.resolve_mode("auto", "user: hello"), "episodic")
        self.assertNotEqual(modes.resolve_mode("auto", "def f(): pass"), "episodic")
        with patch.dict(os.environ, {"NEVERTWICE_EXTRACT_MODE": "episodic",
                                     "NEVERTWICE_EPISODIC_INDEX": "0"}):
            with self.assertRaises(ValueError):
                modes.check_mode_config()

    # ── 2. All 5 entry points work with llm_available() == False ────────────

    def test_api_capture_session_offline_episodic(self):
        text = (f"user: Yesterday I adopted a greyhound named Pepper. key={SECRET}\n"
                "assistant: Congratulations! You could try agility training.")
        res = api.capture_session(text, project=PROJECT, session_id="ep-api-1",
                                  date="2023-05-20")
        self.assertTrue(res["stored"])
        self.assertIs(res["relevant"], True)
        self.assertEqual(res["patterns"], 0)
        self.assertEqual(res["mistakes"], 0)
        self.assertEqual(res["decisions"], 0)
        self.assertFalse(m.llm_available())

        ep_files = list((self.vault / "Episodes").glob("*.md"))
        self.assertTrue(ep_files)
        raw_joined = "\n".join(p.read_text(encoding="utf-8") for p in ep_files)
        self.assertNotIn(SECRET, raw_joined)
        self.assertIn("Pepper", raw_joined)
        self.assertIn("[2023-05-19]", raw_joined)

        db = m.load_processed()
        self.assertIn("ep-api-1", db)

        hits = api.recall("greyhound Pepper", project=PROJECT, k=5, xrerank=False)
        self.assertTrue(any("Pepper" in h["description"] for h in hits), repr(hits))

    def test_api_capture_session_embed_false_zero_model_calls(self):
        text = "user: My backup router uses channel 11 in the workshop."
        with patch.object(m, "embedder_available", return_value=True), \
                patch.object(m, "embed_text", side_effect=_no_embed), \
                patch.object(m, "register_note_text", wraps=m.register_note_text) as reg:
            res = api.capture_session(text, project=PROJECT, session_id="ep-api-noemb",
                                      date="2023-05-20", embed=False)
        self.assertTrue(res["stored"])
        reg.assert_called_once()
        hits = api.recall("backup router channel", project=PROJECT, k=5, xrerank=False)
        self.assertTrue(any("channel 11" in h["description"] for h in hits))

    def test_ingest_single_and_sweep_offline_episodic(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            f = d / "chat.md"
            f.write_text("Conversation from 2023-05-20:\nuser: Yesterday I bought a lathe.",
                         encoding="utf-8")
            out, err = io.StringIO(), io.StringIO()
            with patch.object(sys, "argv", [
                "ingest.py", "--project", PROJECT, "--file", str(f),
                "--session-id", "ep-ing-single",
            ]), redirect_stdout(out), redirect_stderr(err):
                ingest.main()
            self.assertIn("[ingest] OK", out.getvalue(), err.getvalue())
            self.assertIn("ep-ing-single", m.load_processed())

            f2 = d / "chat2.md"
            f2.write_text("Conversation from 2023-06-10:\nuser: Bought cedar planks.",
                          encoding="utf-8")
            args = type("Args", (), {
                "dir": str(d), "glob": "*.md", "recursive": False,
            })()
            out2, err2 = io.StringIO(), io.StringIO()
            with redirect_stdout(out2), redirect_stderr(err2):
                ingest._sweep(args, PROJECT, "tester")
            self.assertIn("2 new", out2.getvalue(), err2.getvalue())
            self.assertTrue(any("cedar planks" in r["desc"]
                                for r in episodic_store.load(self.vault).values()))

    def test_watch_poll_cycle_offline_episodic(self):
        old_settle = watch.SETTLE_S
        watch.SETTLE_S = 0
        self.addCleanup(setattr, watch, "SETTLE_S", old_settle)
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            (d / "sess.jsonl").write_text(
                "Conversation from 2023-05-20:\nuser: Installed copper grounding rod.",
                encoding="utf-8")
            targets = [watch.Target("bot", d, ["*.jsonl"], False, PROJECT)]
            n = watch.poll_cycle(targets)
            self.assertEqual(n, 1)
            self.assertTrue(any("grounding rod" in r["desc"]
                                for r in episodic_store.load(self.vault).values()))

        # Control: auto mode with llm_available=False still yields 0.
        with tempfile.TemporaryDirectory() as td2, \
                patch.dict(os.environ, {"NEVERTWICE_EXTRACT_MODE": "auto"}):
            d2 = Path(td2)
            (d2 / "sess.jsonl").write_text("user: hello world", encoding="utf-8")
            targets2 = [watch.Target("bot", d2, ["*.jsonl"], False, PROJECT)]
            self.assertEqual(watch.poll_cycle(targets2), 0)

    def test_hook_session_end_offline_episodic(self):
        payload = {
            "hook_event_name": "SessionEnd",
            "session_id": "ep-hook-1",
            "cwd": str(ROOT),
            "project": PROJECT,
            "transcript_text": "Conversation from 2023-05-20:\nuser: Welded the bench frame.",
        }
        stdin = io.StringIO(__import__("json").dumps(payload))
        with patch.object(sys, "stdin", stdin):
            m.main()
        self.assertFalse(m.llm_available())
        self.assertIn("ep-hook-1", m.load_processed())
        self.assertTrue(any("bench frame" in r["desc"]
                            for r in episodic_store.load(self.vault).values()))

    def test_process_now_skips_llm_context_compaction_in_episodic_mode(self):
        cdir = self.vault / "Context"
        cdir.mkdir(parents=True, exist_ok=True)
        cf = cdir / f"{PROJECT}.md"
        head = f"---\nproject: {PROJECT}\ntype: context\n---\n\n# Context: {PROJECT}\n\n"
        entries = "".join(f"\n## 2026-05-{i:02d} 10:00\n" + ("x" * 1500) + "\n"
                          for i in range(1, 16))
        cf.write_text(head + entries, encoding="utf-8")
        self.assertGreater(len(cf.read_bytes()), m.CONTEXT_MAX_BYTES)

        seen_allow = []
        orig_maintain = m.maintain_contexts

        def spy_maintain(allow_llm=True):
            seen_allow.append(allow_llm)
            return orig_maintain(allow_llm=allow_llm)

        with tempfile.TemporaryDirectory() as pdir, \
                patch.object(m, "PROJECTS_ROOT", Path(pdir)), \
                patch.object(m, "maintain_contexts", side_effect=spy_maintain), \
                redirect_stdout(io.StringIO()):
            process_now._run(t0=0.0)
        self.assertEqual(seen_allow, [False])

    # ── 3. Retryable failure semantics & publication order ──────────────────

    def test_episode_construction_failure_is_not_swallowed_and_retries(self):
        db = {}
        text = "user: Ordered titanium bolts for the gantry."
        with patch.object(episodic, "extract_episodic_chunks",
                          side_effect=RuntimeError("chunker boom")):
            with self.assertRaisesRegex(RuntimeError, "chunker boom"):
                m.process_session("ep-retry-1", str(ROOT), "", "ingest", db,
                                  transcript_text=text, project_override=PROJECT,
                                  timestamp="2023-05-20")
        self.assertNotIn("ep-retry-1", db)
        self.assertNotIn("ep-retry-1", m.load_processed())

        ok = m.process_session("ep-retry-1", str(ROOT), "", "ingest", db,
                               transcript_text=text, project_override=PROJECT,
                               timestamp="2023-05-20")
        self.assertTrue(ok)
        self.assertIn("ep-retry-1", m.load_processed())

    def test_index_failure_preserves_markdown_and_stays_retryable(self):
        db = {}
        text = "user: Replaced spindle bearing with SKF 6204."
        with patch.object(m, "update_embeddings", return_value=False):
            with self.assertRaises(m.CacheWriteUnavailable):
                m.process_session("ep-idx-fail", str(ROOT), "", "ingest", db,
                                  transcript_text=text, project_override=PROJECT,
                                  timestamp="2023-05-20")
        ep_files = list((self.vault / "Episodes").glob("*.md"))
        self.assertTrue(ep_files, "canonical Episodes/ markdown must exist before index publish")
        first_ids = set(episodic_store.load(self.vault).keys())
        self.assertNotIn("ep-idx-fail", m.load_processed())

        ok = m.process_session("ep-idx-fail", str(ROOT), "", "ingest", db,
                               transcript_text=text, project_override=PROJECT,
                               timestamp="2023-05-20")
        self.assertTrue(ok)
        self.assertEqual(set(episodic_store.load(self.vault).keys()), first_ids)
        self.assertIn("ep-idx-fail", m.load_processed())

    # ── 4. Contradictory config rejection ───────────────────────────────────

    def test_contradictory_config_rejected_on_all_entrypoints(self):
        with patch.dict(os.environ, {"NEVERTWICE_EXTRACT_MODE": "episodic",
                                     "NEVERTWICE_EPISODIC_INDEX": "0"}):
            with self.assertRaises(ValueError):
                api.capture_session("user: hi", project=PROJECT, session_id="bad-api")
            with self.assertRaises(ValueError):
                m.process_session("bad-ps", str(ROOT), "", "ingest", {},
                                  transcript_text="user: hi", project_override=PROJECT)
            with tempfile.TemporaryDirectory() as td:
                d = Path(td)
                f = d / "a.md"
                f.write_text("user: hello", encoding="utf-8")
                with patch.object(sys, "argv", [
                    "ingest.py", "--project", PROJECT, "--file", str(f),
                ]), redirect_stderr(io.StringIO()):
                    with self.assertRaises(SystemExit) as cm:
                        ingest.main()
                    self.assertNotEqual(cm.exception.code, 0)
                args = type("Args", (), {"dir": str(d), "glob": "*.md", "recursive": False})()
                with redirect_stderr(io.StringIO()):
                    with self.assertRaises(SystemExit) as cm2:
                        ingest._sweep(args, PROJECT, "bot")
                    self.assertNotEqual(cm2.exception.code, 0)
                targets = [watch.Target("bot", d, ["*.md"], False, PROJECT)]
                old_settle = watch.SETTLE_S
                watch.SETTLE_S = 0
                try:
                    with redirect_stderr(io.StringIO()):
                        self.assertEqual(watch.poll_cycle(targets), 0)
                finally:
                    watch.SETTLE_S = old_settle
            payload = {
                "hook_event_name": "SessionEnd",
                "session_id": "bad-hook",
                "cwd": str(ROOT),
                "project": PROJECT,
                "transcript_text": "user: hello",
            }
            with patch.object(sys, "stdin", io.StringIO(__import__("json").dumps(payload))):
                m.main()
            self.assertNotIn("bad-hook", m.load_processed())

    # ── 5. Undated historical import safety ─────────────────────────────────

    def test_undated_import_does_not_fabricate_today_or_resolve_relative(self):
        today = datetime.now().strftime("%Y-%m-%d")
        res = api.capture_session("user: Yesterday I adopted a dog named Rex.",
                                  project=PROJECT, session_id="ep-undated", date=None)
        self.assertTrue(res["stored"])
        sources = episodic_store.load(self.vault)
        self.assertEqual(len(sources), 1)
        stem, row = next(iter(sources.items()))
        self.assertTrue(stem.startswith("episode-unknown-"), stem)
        self.assertIn("[Date: unknown | Speaker: user]", row["desc"])
        self.assertNotIn(today, row["desc"])
        self.assertNotRegex(row["desc"], r"Yesterday \[\d{4}-\d{2}-\d{2}\]")

    def test_header_date_recovered_for_undated_call(self):
        text = "Conversation from 2023-05-20:\nuser: Yesterday I adopted Rex."
        res = api.capture_session(text, project=PROJECT, session_id="ep-header-date",
                                  date=None)
        self.assertTrue(res["stored"])
        sources = episodic_store.load(self.vault)
        stem, row = next(iter(sources.items()))
        self.assertTrue(stem.startswith("episode-2023-05-20-"), stem)
        self.assertIn("[Date: 2023-05-20 | Speaker: user]", row["desc"])
        self.assertIn("Yesterday [2023-05-19]", row["desc"])

    def test_undated_assistant_frame_compacted_and_session_key_safe(self):
        desc = ("[Date: unknown] [Assistant context \u2014 hypothetical/suggestion ONLY, "
                "NOT a confirmed user fact; use ONLY if asked about assistant "
                "suggestions/hypotheticals, otherwise treat as unprovided/unanswerable] "
                "Maybe try route B.")
        stem = "episode-unknown-s-0"
        saved = episodic_store.persist(
            self.vault, "undated-asst", PROJECT,
            [(stem, "pattern", PROJECT, "Episode unknown s-0", desc, "", 0.55)], {})
        m.register_note_text(saved)
        _fresh, note = m._injection_note({"stem": stem, "ntype": "pattern", "project": PROJECT,
                                          "title": "Episode unknown s-0"})
        self.assertIn("[Date: unknown]", note)
        self.assertIn("[Assistant context", note)
        self.assertNotIn("otherwise treat as unprovided/unanswerable", note)
        # Grouping helper handles short tail on episode-unknown-s-0 cleanly.
        self.assertEqual(search._ep_sess_key(stem), "episode-unknown-s")
        self.assertEqual(m._ep_sess_key(stem), "episode-unknown-s")

    def test_invalid_calendar_header_date_falls_back_to_unknown_without_dropping_chunks(self):
        text = "Conversation from 2023-02-30:\nuser: Remember the brass valve."
        res = api.capture_session(text, project=PROJECT, session_id="ep-bad-cal-date", date=None)
        self.assertTrue(res["stored"])
        sources = episodic_store.load(self.vault)
        self.assertEqual(len(sources), 1)
        stem, row = next(iter(sources.items()))
        self.assertTrue(stem.startswith("episode-unknown-"), stem)
        self.assertIn("[Date: unknown | Speaker: user]", row["desc"])
        self.assertIn("brass valve", row["desc"])
        self.assertNotIn("2023-02-30", row["desc"])

    def test_process_session_rejects_contradictory_config_before_marking_untracked_or_empty(self):
        with patch.dict(os.environ, {"NEVERTWICE_EXTRACT_MODE": "episodic",
                                     "NEVERTWICE_EPISODIC_INDEX": "0"}):
            db = {}
            with patch.object(m, "is_tracked_project", return_value=False):
                with self.assertRaises(ValueError):
                    m.process_session("bad-untracked", "/tmp/not-a-project", "", "ingest", db,
                                      transcript_text="user: hi")
            self.assertNotIn("bad-untracked", db)
            self.assertNotIn("bad-untracked", m.load_processed())

            db2 = {}
            with self.assertRaises(ValueError):
                m.process_session("bad-empty", str(ROOT), "", "ingest", db2,
                                  transcript_text="   ", project_override=PROJECT)
            self.assertNotIn("bad-empty", db2)
            self.assertNotIn("bad-empty", m.load_processed())


if __name__ == "__main__":
    result = unittest.main(verbosity=2, exit=False).result
    raise SystemExit(0 if result.testsRun > 0 and result.wasSuccessful() else 1)
