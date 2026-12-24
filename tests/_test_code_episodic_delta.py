"""V1.1: deterministic 0-LLM code-episodic capture, session-scoped delta injection,
and entity/file-coverage abstention gate.

Hermetic and offline: uses temporary sandboxes via make_sandbox and disables
live telemetry mutations. The LLM generator is rigged to fail the test if called.
"""
from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import time
import unittest
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(HERE), str(ROOT)]
import _env_guard  # noqa: F401,E402
from _sandbox import make_sandbox  # noqa: E402
from nevertwice import (  # noqa: E402
    api,
    capture,
    episodic_store,
    guards,
    ingest,
    memory_hook as m,
    modes,
    process_now,
    schemas,
    watch,
)

PROJECT = "v11_code_demo"
SECRET = "sk-" + "q" * 40


def _fail_llm(*args, **kwargs):
    raise AssertionError("code-episodic called LLM")


def _no_embed(*args, **kwargs):
    raise AssertionError("embed=False called embed_text")


def _capture_json_stdout(fn, *args, **kwargs) -> str:
    buf = io.StringIO()
    with redirect_stdout(buf):
        fn(*args, **kwargs)
    return buf.getvalue()


class CodeEpisodicDeltaTests(unittest.TestCase):
    def setUp(self):
        self.vault = make_sandbox(m, offline=True)
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.dict(os.environ, {
            "NEVERTWICE_EXTRACT_MODE": "code-episodic",
            "NEVERTWICE_EPISODIC_INDEX": "1",
            "NEVERTWICE_TELEMETRY_READONLY": "1",
            "NEVERTWICE_COVERAGE_GATE": "entities",
        }))
        self.stack.enter_context(patch.object(m, "git_autocommit"))
        self.stack.enter_context(patch.object(m, "generate_json", side_effect=_fail_llm))
        self.stack.enter_context(patch.object(m, "llm_available", return_value=False))

    # ── 1. modes.py contract ────────────────────────────────────────────────

    def test_modes_code_episodic_exports_and_resolution(self):
        self.assertIn("code-episodic", modes.VALID_MODES)
        self.assertEqual(modes.resolve_mode("code-episodic", "user: hi"), "code-episodic")
        self.assertEqual(modes.resolve_mode("code_episodic", "def f(): pass"), "code-episodic")
        self.assertEqual(modes.resolve_mode("auto", "def f(): pass"), "code")
        self.assertNotEqual(modes.resolve_mode("auto", "user: hello"), "code-episodic")
        self.assertTrue(modes.is_code_episodic_mode("code-episodic"))
        self.assertTrue(modes.is_code_episodic_mode("code_episodic"))
        self.assertFalse(modes.is_code_episodic_mode("episodic"))
        self.assertFalse(modes.is_episodic_mode("code-episodic"))
        self.assertTrue(modes.is_zero_llm_mode("episodic"))
        self.assertTrue(modes.is_zero_llm_mode("code-episodic"))
        self.assertTrue(modes.is_zero_llm_mode("code_episodic"))
        self.assertFalse(modes.is_zero_llm_mode("code"))
        self.assertFalse(modes.is_zero_llm_mode("all"))
        self.assertEqual(modes.mode_prompt_rubric("code-episodic"), "")
        self.assertEqual(modes.mode_prompt_rubric("code_episodic"), "")
        with patch.dict(os.environ, {"NEVERTWICE_EPISODIC_INDEX": "0"}):
            modes.check_mode_config("code-episodic")
            with self.assertRaises(ValueError):
                modes.check_mode_config("episodic")
        self.assertTrue(m.capture_backend_available())

    # ── 2. Deterministic 0-LLM code_episodic extractor ──────────────────────

    def test_extract_code_signatures_traceback_diff_and_determinism(self):
        from nevertwice import code_episodic

        transcript = (
            "USER: Run pytest tests/test_clock.py and fix the naive datetime crash in event_clock.py.\n"
            "TOOL[Bash]: {\"command\": \"pytest tests/test_clock.py\"}\n"
            "tool: {\"tool_use_id\": \"t1\", \"is_error\": true, \"content\": "
            "\"Traceback (most recent call last):\\n"
            "  File \\\"src/event_clock.py\\\", line 14, in parse_deadline\\n"
            "    return target - datetime.now()\\n"
            "TypeError: can't subtract offset-naive and offset-aware datetimes\"}\n"
            "ASSISTANT: Fixed the naive datetime subtraction in src/event_clock.py.\n"
            "```diff\n"
            "--- a/src/event_clock.py\n"
            "+++ b/src/event_clock.py\n"
            "-    return target - datetime.now()\n"
            "+    return target - datetime.now(timezone.utc)\n"
            "```\n"
            "USER: Re-ran pytest tests/test_clock.py: 4 passed, 0 failed.\n"
        )
        t0 = time.perf_counter()
        first = code_episodic.extract_code_signatures(transcript)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        second = code_episodic.extract_code_signatures(transcript)

        self.assertEqual(first, second, "extractor must be deterministic")
        self.assertLess(elapsed_ms, 100.0, f"extractor too slow: {elapsed_ms:.1f} ms")
        self.assertGreaterEqual(len(first), 1)
        item = first[0]
        self.assertEqual(item["ntype"], "mistake")
        self.assertEqual(item["error_type"], "TypeError")
        self.assertTrue(any("event_clock.py" in f for f in item["files"]), item)
        self.assertIn("parse_deadline", item["symbols"])
        self.assertIn("pytest tests/test_clock.py", item["command"])
        self.assertTrue(item["verified"])
        self.assertTrue(item["description"])
        self.assertTrue(item["prevention"])
        self.assertIn("datetime.now()", item["description"] + " " + item["prevention"])

    def test_extract_code_signatures_concise_and_non_bug(self):
        from nevertwice import code_episodic

        concise = (
            "USER: Fixed money rounding bug in ledger_calc.py: float arithmetic caused "
            "0.1 + 0.2 precision drift. Replaced `float(amount)` with `Decimal(str(amount))` "
            "and verified tests pass.\n"
            "ASSISTANT: Also fixed catalog_db.py where f-string SQL query risked SQL injection; "
            "avoid f-string SQL and use parameterized `?` queries instead. 3 passed.\n"
        )
        items = code_episodic.extract_code_signatures(concise)
        self.assertGreaterEqual(len(items), 1)
        joined = json.dumps(items, ensure_ascii=False).lower()
        self.assertIn("ledger_calc.py", joined)
        self.assertIn("float", joined)

        discussion = (
            "USER: Let's talk about our roadmap for next quarter and hiring plans.\n"
            "ASSISTANT: Sounds good, we should prioritize customer interviews first.\n"
        )
        self.assertEqual(code_episodic.extract_code_signatures(discussion), [])

    # ── 3. End-to-end 0-LLM capture + guard distillation ────────────────────

    def test_capture_code_episodic_writes_mistake_redacts_and_mints_guard(self):
        transcript = (
            f"USER: pytest tests/test_clock.py failed with key={SECRET}.\n"
            "Traceback (most recent call last):\n"
            "  File \"event_clock.py\", line 14, in elapsed\n"
            "    return target - datetime.now()\n"
            "TypeError: can't subtract offset-naive and offset-aware datetimes\n"
            "```diff\n"
            "--- a/event_clock.py\n"
            "+++ b/event_clock.py\n"
            "-    return target - datetime.now()\n"
            "+    return target - datetime.now(timezone.utc)\n"
            "```\n"
            "ASSISTANT: 2 passed, 0 failed.\n"
        )
        with patch.object(m, "embedder_available", return_value=True), \
                patch.object(m, "embed_text", side_effect=_no_embed):
            res = api.capture_session(transcript, project=PROJECT, session_id="ce-api-1",
                                      date="2026-12-01", embed=False)
        self.assertTrue(res["stored"])
        self.assertIs(res["relevant"], True)
        self.assertGreaterEqual(res["mistakes"], 1)
        self.assertFalse(m.llm_available())

        mistake_files = list((self.vault / "Mistakes").glob("*.md"))
        self.assertGreaterEqual(len(mistake_files), 1)
        raw_md = "\n".join(p.read_text(encoding="utf-8") for p in mistake_files)
        self.assertNotIn(SECRET, raw_md)
        self.assertIn("event_clock.py", raw_md)
        cache_raw = (self.vault / ".embeddings_cache.json").read_text(encoding="utf-8")
        self.assertNotIn(SECRET, cache_raw)

        hits = api.recall("event_clock.py TypeError datetime", project=PROJECT, k=5, xrerank=False)
        self.assertTrue(any("event_clock.py" in (h["title"] + " " + h["description"]) for h in hits), repr(hits))

        # Guards can be distilled directly from the 0-LLM mistake note with use_llm=False
        minted = guards.generate_from_vault(PROJECT, use_llm=False)
        self.assertGreaterEqual(minted, 1)
        fired = guards.check("delta = target - datetime.now()", project=PROJECT)
        self.assertTrue(fired, "guard minted from 0-LLM code-episodic note must fire on datetime.now()")
        # Safe aware call must NOT fire the naive datetime guard
        self.assertEqual(guards.check("delta = target - datetime.now(timezone.utc)", project=PROJECT), [])

    def test_code_episodic_pure_discussion_fallback_and_index_flag(self):
        discussion = (
            "Conversation from 2026-12-01:\n"
            "user: Remember that our staging domain uses eu-west region.\n"
            "assistant: Noted.\n"
        )
        res = api.capture_session(discussion, project=PROJECT, session_id="ce-disc-1",
                                  date="2026-12-01", embed=False)
        self.assertTrue(res["stored"])
        self.assertEqual(res["mistakes"], 0)
        self.assertTrue(list((self.vault / "Episodes").glob("*.md")))

        with patch.dict(os.environ, {"NEVERTWICE_EPISODIC_INDEX": "0"}):
            res2 = api.capture_session(discussion, project=PROJECT, session_id="ce-disc-2",
                                       date="2026-12-02", embed=False)
        self.assertFalse(res2["stored"])

    def test_code_episodic_index_failure_stays_retryable(self):
        transcript = (
            "Traceback (most recent call last):\n"
            "  File \"config_loader.py\", line 9, in load_cfg\n"
            "    return yaml.load(raw)\n"
            "yaml.constructor.ConstructorError: could not determine constructor\n"
            "Fix: use yaml.safe_load(raw). Verified 1 passed.\n"
        )
        db = {}
        with patch.object(m, "update_embeddings", return_value=False):
            with self.assertRaises(m.CacheWriteUnavailable):
                m.process_session("ce-retry-1", str(ROOT), "", "ingest", db,
                                  transcript_text=transcript, project_override=PROJECT,
                                  timestamp="2026-12-01")
        self.assertTrue(list((self.vault / "Mistakes").glob("*.md")))
        self.assertNotIn("ce-retry-1", m.load_processed())

        ok = m.process_session("ce-retry-1", str(ROOT), "", "ingest", db,
                               transcript_text=transcript, project_override=PROJECT,
                               timestamp="2026-12-01")
        self.assertTrue(ok)
        self.assertIn("ce-retry-1", m.load_processed())

    def test_code_episodic_all_entrypoints_offline(self):
        sample = (
            "Traceback (most recent call last):\n"
            "  File \"parser_mod.py\", line 5, in parse_x\n"
            "    return yaml.load(text)\n"
            "TypeError: unsafe loader\n"
            "```diff\n"
            "-    return yaml.load(text)\n"
            "+    return yaml.safe_load(text)\n"
            "```\n"
            "1 passed.\n"
        )
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            f = d / "sess1.md"
            f.write_text(sample, encoding="utf-8")
            out, err = io.StringIO(), io.StringIO()
            with patch.object(sys, "argv", [
                "ingest.py", "--project", PROJECT, "--file", str(f),
                "--session-id", "ce-ing-1",
            ]), redirect_stdout(out), redirect_stderr(err):
                ingest.main()
            self.assertIn("[ingest] OK", out.getvalue(), err.getvalue())
            self.assertIn("ce-ing-1", m.load_processed())

        old_settle = watch.SETTLE_S
        watch.SETTLE_S = 0
        self.addCleanup(setattr, watch, "SETTLE_S", old_settle)
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            (d / "w.jsonl").write_text(sample.replace("parser_mod.py", "watch_mod.py"), encoding="utf-8")
            n = watch.poll_cycle([watch.Target("bot", d, ["*.jsonl"], False, PROJECT)])
            self.assertEqual(n, 1)

        payload = {
            "hook_event_name": "SessionEnd",
            "session_id": "ce-hook-1",
            "cwd": str(ROOT),
            "project": PROJECT,
            "transcript_text": sample.replace("parser_mod.py", "hook_mod.py"),
        }
        with patch.object(sys, "stdin", io.StringIO(json.dumps(payload))):
            m.main()
        self.assertIn("ce-hook-1", m.load_processed())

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

    # ── 4. Session-scoped delta injection + stable compact prefix ───────────

    def test_hook_session_start_seeds_ledger_and_prompt_recall_is_delta(self):
        project_dir = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(project_dir, ignore_errors=True))
        proj_slug = m.derive_project_from_cwd(str(project_dir))
        with patch.object(m, "is_tracked_project", return_value=True):
            s1 = api.remember(
                "Avoid float money in ledger_calc.py",
                project=proj_slug, type="mistake",
                description="Float arithmetic in ledger_calc.py drifted invoice totals.",
                prevention="Never use float for money; use Decimal cents.",
                embed=False,
            )
            self.assertTrue(s1)

            # 1-arg back-compat call must still work and write no ledger file.
            out_legacy = _capture_json_stdout(m.emit_session_start_context, str(project_dir))
            self.assertIn("ledger_calc.py", out_legacy)
            self.assertFalse(list(m.PROMPT_RECALL_STATE_DIR.glob("*.json"))
                             if m.PROMPT_RECALL_STATE_DIR.exists() else False)

            # SessionStart via main() with session_id seeds .prompt_recall/<sid>.json (count stays 0).
            sid = "sess-delta-1"
            ss_payload = {"hook_event_name": "SessionStart", "session_id": sid, "cwd": str(project_dir)}
            with patch.object(sys, "stdin", io.StringIO(json.dumps(ss_payload))), \
                    patch.object(m, "has_unprocessed", return_value=False):
                out_ss = _capture_json_stdout(m.main)
            self.assertIn("ledger_calc.py", out_ss)
            state = m._load_prompt_recall_state(sid)
            self.assertIn(s1, state["injected"])
            self.assertEqual(state["count"], 0)

            # Immediate UserPromptSubmit for the SAME lesson delivers 0 re-sent stems (silent).
            up_payload = {
                "hook_event_name": "UserPromptSubmit",
                "session_id": sid,
                "cwd": str(project_dir),
                "prompt": "Add add_invoice_total to ledger_calc.py",
            }
            with patch.object(sys, "stdin", io.StringIO(json.dumps(up_payload))):
                out_up1 = _capture_json_stdout(m.main)
            self.assertEqual(out_up1, "")

            # Add a second lesson for the same file -> delta prompt delivers ONLY the new stem.
            s2 = api.remember(
                "Validate currency code in ledger_calc.py",
                project=proj_slug, type="mistake",
                description="Missing ISO currency validation in ledger_calc.py caused mismatched sums.",
                prevention="Assert matching ISO currency before summing in ledger_calc.py.",
                embed=False,
            )
            with patch.object(sys, "stdin", io.StringIO(json.dumps(up_payload))):
                out_up2 = _capture_json_stdout(m.main)
            self.assertTrue(out_up2)
            ctx2 = json.loads(out_up2)["hookSpecificOutput"]["additionalContext"]
            self.assertIn("Validate currency code", ctx2)
            self.assertNotIn("Avoid float money", ctx2)
            state2 = m._load_prompt_recall_state(sid)
            self.assertIn(s1, state2["injected"])
            self.assertIn(s2, state2["injected"])

            # PreCompact wipes ledger so post-compaction recall works again.
            pc_payload = {"hook_event_name": "PreCompact", "session_id": sid, "cwd": str(project_dir)}
            with patch.object(sys, "stdin", io.StringIO(json.dumps(pc_payload))), \
                    patch.object(m, "acquire_lock", return_value=False):
                m.main()
            self.assertFalse(m._prompt_recall_state_path(sid).exists())

            with patch.object(sys, "stdin", io.StringIO(json.dumps(up_payload))):
                out_up3 = _capture_json_stdout(m.main)
            self.assertIn("ledger_calc.py", out_up3)

    def test_api_session_recall_prefix_delta_budget_and_persist(self):
        s_money = api.remember(
            "Avoid float money in ledger_calc.py",
            project=PROJECT, type="mistake",
            description="Float rounding error in ledger_calc.py broke invoice totals.",
            prevention="Use Decimal cents instead of float.",
            embed=False,
        )
        s_auth = api.remember(
            "Handle missing sub claim in auth_guard.py",
            project=PROJECT, type="mistake",
            description="KeyError in auth_guard.py verify_token when sub claim is missing.",
            prevention="Use token.get('sub') and raise AuthError when absent.",
            embed=False,
        )
        s_curr = api.remember(
            "Normalize rounding mode in ledger_calc.py",
            project=PROJECT, type="decision",
            description="Always use ROUND_HALF_EVEN in ledger_calc.py invoice calculations.",
            prevention="Pass rounding=ROUND_HALF_EVEN explicitly.",
            embed=False,
        )
        ledger = api.session_ledger("api-delta-1", persist=True)

        # Turn 1: tight budget admits only 1 hit -> must NOT mark omitted stem as seen!
        r1 = api.session_recall(
            "Fix invoice rounding in ledger_calc.py",
            project=PROJECT, ledger=ledger, k=5, max_chars=210, xrerank=False,
        )
        self.assertFalse(r1["abstained"])
        self.assertTrue(r1["is_prefix"])
        self.assertEqual(r1["reason"], "ok")
        self.assertLessEqual(len(r1["text"]), 210)
        self.assertEqual(len(r1["delivered_stems"]), 1)
        for h in r1["hits"]:
            self.assertEqual(schemas.conforms(h, "RetrievalHit"), [])
        first_stem = r1["delivered_stems"][0]
        other_ledger_stem = s_curr if first_stem == s_money else s_money
        self.assertNotIn(other_ledger_stem, ledger.delivered_stems)

        # Turn 2: same topic with room delivers ONLY the previously omitted stem (delta, not prefix).
        r2 = api.session_recall(
            "Fix invoice rounding in ledger_calc.py",
            project=PROJECT, ledger=ledger, k=5, max_chars=1200, xrerank=False,
        )
        self.assertFalse(r2["abstained"])
        self.assertFalse(r2["is_prefix"])
        self.assertEqual(r2["delivered_stems"], [other_ledger_stem])
        self.assertGreaterEqual(r2["skipped_seen"], 1)

        # Turn 3: same topic again -> 0 tokens, all_seen abstention.
        r3 = api.session_recall(
            "Fix invoice rounding in ledger_calc.py",
            project=PROJECT, ledger=ledger, k=5, max_chars=1200, xrerank=False,
        )
        self.assertTrue(r3["abstained"])
        self.assertEqual(r3["text"], "")
        self.assertEqual(r3["delivered_stems"], [])
        self.assertEqual(r3["reason"], "all_seen")

        # Persisted ledger reload across "restart" remembers delivered stems.
        reloaded = api.session_ledger("api-delta-1", persist=True)
        self.assertIn(s_money, reloaded.delivered_stems)
        self.assertIn(s_curr, reloaded.delivered_stems)
        r4 = api.session_recall(
            "Fix verify_token KeyError in auth_guard.py",
            project=PROJECT, ledger=reloaded, k=5, max_chars=1200, xrerank=False,
        )
        self.assertFalse(r4["abstained"])
        self.assertEqual(r4["delivered_stems"], [s_auth])
        self.assertNotIn("ledger_calc.py", r4["text"])

        # MemorySession.recall_delta wrapper
        sess = capture.MemorySession(project=PROJECT, session_id="mem-sess-delta")
        rs1 = sess.recall_delta("Fix verify_token KeyError in auth_guard.py", max_chars=1200, xrerank=False)
        self.assertFalse(rs1["abstained"])
        rs2 = sess.recall_delta("Fix verify_token KeyError in auth_guard.py", max_chars=1200, xrerank=False)
        self.assertTrue(rs2["abstained"])
        self.assertEqual(rs2["text"], "")

    # ── 5. Entity/file-coverage abstention gate ─────────────────────────────

    def test_coverage_abstention_gate_modes(self):
        from nevertwice import session_delta

        api.remember(
            "Handle KeyError in auth.py verify_token",
            project=PROJECT, type="mistake",
            description="KeyError raised in auth.py verify_token on missing role.",
            prevention="Check role key safely with token.get('role').",
            embed=False,
        )
        api.remember(
            "Retry OperationalError on sqlite3 lock",
            project=PROJECT, type="mistake",
            description="sqlite3.OperationalError when concurrent writers lock the database.",
            prevention="Enable busy_timeout and retry transient locks.",
            embed=False,
        )

        # File mismatch MUST abstain (0 tokens) even when recall returns a lexically overlapping hit.
        r_miss_overlap = api.session_recall(
            "Fix missing role bug in billing.py",
            project=PROJECT, session_id="cov-1a", k=5, coverage_gate=True, xrerank=False,
        )
        self.assertTrue(r_miss_overlap["abstained"])
        self.assertEqual(r_miss_overlap["reason"], "coverage_abstain")
        self.assertEqual(r_miss_overlap["text"], "")
        self.assertEqual(r_miss_overlap["hits"], [])

        # Completely disjoint query also abstains at 0 tokens (no_hits or coverage_abstain).
        r_miss = api.session_recall(
            "Fix tax calculation bug in billing.py",
            project=PROJECT, session_id="cov-1", k=5, coverage_gate=True, xrerank=False,
        )
        self.assertTrue(r_miss["abstained"])
        self.assertIn(r_miss["reason"], ("no_hits", "coverage_abstain"))
        self.assertEqual(r_miss["text"], "")
        self.assertEqual(r_miss["hits"], [])

        # Same-file new-function task MUST pass.
        r_file = api.session_recall(
            "Add rotate_refresh_token helper to auth.py",
            project=PROJECT, session_id="cov-2", k=5, coverage_gate=True, xrerank=False,
        )
        self.assertFalse(r_file["abstained"])
        self.assertIn("auth.py", r_file["text"])

        # Symbol match without filename MUST pass.
        r_sym = api.session_recall(
            "Fix OperationalError when locking database",
            project=PROJECT, session_id="cov-3", k=5, coverage_gate=True, xrerank=False,
        )
        self.assertFalse(r_sym["abstained"])
        self.assertIn("OperationalError", r_sym["text"])

        # Strict prose mismatch MUST abstain; off mode bypasses.
        r_prose = api.session_recall(
            "Configure kubernetes ingress TLS certificates",
            project=PROJECT, session_id="cov-4", k=5, coverage_gate=True, xrerank=False,
        )
        self.assertTrue(r_prose["abstained"])

        synthetic_hits = [{"stem": "h1", "ntype": "mistake", "title": "Auth KeyError in auth.py"}]
        kept_off, dropped_off = session_delta.filter_by_coverage(
            "Fix billing.py", synthetic_hits, mode="off"
        )
        self.assertEqual((len(kept_off), dropped_off), (1, 0))
        kept_ent, dropped_ent = session_delta.filter_by_coverage(
            "plain prose without code anchors", synthetic_hits, mode="entities"
        )
        self.assertEqual((len(kept_ent), dropped_ent), (1, 0))
        kept_strict, dropped_strict = session_delta.filter_by_coverage(
            "kubernetes ingress certificates", synthetic_hits, mode="strict"
        )
        self.assertEqual((len(kept_strict), dropped_strict), (0, 1))

        # Hook abstains on file mismatch and does NOT advance count.
        project_dir = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(project_dir, ignore_errors=True))
        proj_slug = m.derive_project_from_cwd(str(project_dir))
        with patch.object(m, "is_tracked_project", return_value=True):
            api.remember(
                "Handle KeyError in auth.py verify_token",
                project=proj_slug, type="mistake",
                description="KeyError in auth.py verify_token.",
                prevention="Use dict.get.",
                embed=False,
            )
            with patch.object(m, "COVERAGE_GATE_MODE", "entities"):
                out = _capture_json_stdout(
                    m.emit_prompt_recall,
                    str(project_dir),
                    "Fix tax rounding bug in billing.py using auth",
                    "sid-cov-hook",
                )
            self.assertEqual(out, "")
            self.assertEqual(m._load_prompt_recall_state("sid-cov-hook")["count"], 0)

    # ── 6. Review regression tests (F1-F8, F12) ─────────────────────────────

    def test_review_regressions_secrets_quarantine_pack_redos_and_coverage(self):
        from nevertwice import code_episodic, session_delta

        # F1 + F2: secrets inside fileless error title and backticked entities MUST NOT leak
        aws_secret = "AKIA" + "IOSFODNN7EXAMPLE"
        transcript_sec = (
            f"tool: {{\"tool_use_id\": \"t1\", \"is_error\": true, "
            f"\"content\": \"AuthError: rejected token {aws_secret}\"}}\n"
            f"USER: Fixed auth bug in auth.py using token `{aws_secret}`.\n"
        )
        res = api.capture_session(transcript_sec, project=PROJECT, session_id="ce-sec-f1f2",
                                  date="2026-12-03", embed=False)
        self.assertTrue(res["stored"])
        joined_md = "\n".join(p.read_text(encoding="utf-8") for p in (self.vault / "Mistakes").glob("*.md"))
        self.assertNotIn(aws_secret, joined_md)
        self.assertNotIn(aws_secret.lower(), joined_md.lower())

        # F3: refused/quarantined code-episodic items MUST NOT fall through to Episodes/
        ep_dir = self.vault / "Episodes"
        before_eps = set(ep_dir.glob("*.md")) if ep_dir.exists() else set()
        q_transcript = (
            "Traceback (most recent call last):\n"
            "  File \"qmod.py\", line 3, in run_q\n"
            "    return yaml.load(raw)\n"
            "TypeError: unsafe loader\n"
            "Fix: use yaml.safe_load(raw). 1 passed.\n"
        )
        with patch.object(m, "QUARANTINE_MODE", True), \
                patch.object(m, "QUARANTINE_CONF", 0.9):
            res_q = api.capture_session(q_transcript, project=PROJECT, session_id="ce-q-f3",
                                        date="2026-12-04", embed=False)
        self.assertFalse(res_q["stored"])
        after_eps = set(ep_dir.glob("*.md")) if ep_dir.exists() else set()
        self.assertEqual(before_eps, after_eps)

        # F4: compact=False must NOT mark skipped oversized H0 as delivered when H1 is admitted
        h0 = {"stem": "h0-big", "ntype": "mistake", "project": PROJECT,
              "title": "Oversized first hit", "description": "x" * 1400, "prevention": "", "score": 1.0}
        h1 = {"stem": "h1-small", "ntype": "mistake", "project": PROJECT,
              "title": "Small auth.py hit", "description": "auth.py check", "prevention": "", "score": 0.9}
        ledger = api.session_ledger("f4-ledger", persist=False)
        with patch.object(api, "recall", return_value=[h0, h1]):
            r_nf = api.session_recall(
                "auth.py", project=PROJECT, ledger=ledger, k=5, max_chars=260,
                compact=False, coverage_gate=False,
            )
        self.assertFalse(r_nf["abstained"])
        self.assertEqual(r_nf["delivered_stems"], ["h1-small"])
        self.assertNotIn("h0-big", ledger.delivered_stems)

        # F5: unclosed fence flood must complete linearly (no ReDoS hang)
        t0 = time.perf_counter()
        _ = code_episodic.extract_code_signatures("```\n" * 25000)
        self.assertLess(time.perf_counter() - t0, 1.0)

        # F6: emit_prompt_recall must filter coverage BEFORE slicing to PROMPT_RECALL_K
        project_dir = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(project_dir, ignore_errors=True))
        proj_slug = m.derive_project_from_cwd(str(project_dir))
        fake_hits = [
            {"stem": "miss-1", "ntype": "mistake", "title": "alpha.py bug", "project": proj_slug},
            {"stem": "hit-k2", "ntype": "mistake", "title": "billing.py rounding", "project": proj_slug},
        ]
        with patch.object(m, "is_tracked_project", return_value=True), \
                patch.object(m, "PROMPT_RECALL_K", 1), \
                patch.object(m, "COVERAGE_GATE_MODE", "entities"), \
                patch.object(m, "INJECT_CROSS_PROJECT", False), \
                patch.object(m, "retrieve_relevant", return_value=fake_hits):
            out_f6 = _capture_json_stdout(
                m.emit_prompt_recall, str(project_dir), "Fix billing.py total", "sid-f6"
            )
        self.assertIn("billing.py rounding", out_f6)

        # F7: false-pass and false-abstention edge cases
        auth_hit = [{"stem": "2026-12-01-myproj-mistake-auth-bug", "ntype": "mistake",
                     "title": "Auth bug in src/auth/__init__.py using self.user"}]
        self.assertEqual(session_delta.filter_by_coverage(
            "Fix src/billing/__init__.py using self.total", auth_hit, mode="entities")[0], [])
        self.assertEqual(session_delta.filter_by_coverage(
            "Check `mistake` formatting", auth_hit, mode="strict")[0], [])
        self.assertEqual(session_delta.filter_by_coverage(
            "Check `myproj` formatting", auth_hit, mode="entities")[0], [])
        self.assertEqual(session_delta.filter_by_coverage(
            "Check app.log output", [{"stem": "s1", "ntype": "mistake", "title": "Bug in app.py"}],
            mode="entities")[0], [])
        # camelCase and SCREAMING_SNAKE must trigger entity gating
        self.assertEqual(session_delta.filter_by_coverage(
            "Fix rotateRefreshToken", auth_hit, mode="entities")[0], [])
        self.assertEqual(session_delta.filter_by_coverage(
            "Fix MAX_RETRY_LIMIT", auth_hit, mode="entities")[0], [])
        # F8 regressions: snake_phrase matches phrasing when no conflicting file exists,
        # but must NOT bypass an explicit file mismatch when the hit names another file.
        self.assertEqual(len(session_delta.filter_by_coverage(
            "question about pin_memory",
            [{"stem": "s1", "ntype": "pattern", "title": "pin memory tuning"}],
            mode="entities")[0]), 1)
        self.assertEqual(session_delta.filter_by_coverage(
            "Fix user_id in billing.py",
            [{"stem": "s2", "ntype": "mistake", "title": "Auth bug in auth.py checking user id"}],
            mode="entities")[0], [])

        # R1 regression: api.remember(..., embed=False) must NOT call embed_text
        # (even when WRITE_DEDUP_SIM > 0 and embed_cache_usable() is True).
        with patch.object(m, "WRITE_DEDUP_SIM", 0.85), \
                patch.object(m, "embed_cache_usable", return_value=True), \
                patch.object(m, "embed_text", side_effect=_no_embed):
            rem_stem = api.remember(
                "Avoid bare except in parser.py",
                project=PROJECT, type="mistake",
                description="Swallowing KeyboardInterrupt in parser.py.",
                prevention="Catch Exception instead of bare except.",
                embed=False,
            )
        self.assertTrue(rem_stem)

        # F8: cross-minute retry after CacheWriteUnavailable must NOT bump recurrence
        db = {}
        retry_tx = (
            "Traceback (most recent call last):\n"
            "  File \"retry_mod.py\", line 7, in f_retry\n"
            "    return yaml.load(data)\n"
            "TypeError: unsafe loader\n"
            "Fix: use yaml.safe_load(data). 1 passed.\n"
        )
        with patch.object(m, "update_embeddings", return_value=False):
            with self.assertRaises(m.CacheWriteUnavailable):
                m.process_session("ce-f8-same", str(ROOT), "", "ingest", db,
                                  transcript_text=retry_tx, project_override=PROJECT,
                                  timestamp="2026-12-05T10:01:00+00:00")
        ok_f8 = m.process_session("ce-f8-same", str(ROOT), "", "ingest", db,
                                  transcript_text=retry_tx, project_override=PROJECT,
                                  timestamp="2026-12-05T10:09:00+00:00")
        self.assertTrue(ok_f8)
        f8_files = list((self.vault / "Mistakes").glob("*retry_mod*"))
        self.assertEqual(len(f8_files), 1)
        f8_fm, _ = m._read_frontmatter(f8_files[0].read_text(encoding="utf-8"))
        self.assertEqual(int(f8_fm.get("recurrence", 1)), 1)


if __name__ == "__main__":
    result = unittest.main(verbosity=2, exit=False).result
    raise SystemExit(0 if result.testsRun > 0 and result.wasSuccessful() else 1)
