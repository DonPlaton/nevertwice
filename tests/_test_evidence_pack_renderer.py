"""D5 (renderer only): pure opt-in rel_sess evidence pack with chronological date index.

Hermetic and offline: verifies relevance-ordered session grouping, verified
within-session order, canonical capture/position metadata authority, strict
character budget accounting, graceful degradation, and zero change to default
recall() / CLI --json / MCP memory_search outputs or frozen tool/schema contracts.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import sys
import unittest
from contextlib import ExitStack, redirect_stdout
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(HERE), str(ROOT)]
import _env_guard  # noqa: F401,E402
from _sandbox import make_sandbox  # noqa: E402
from nevertwice import (  # noqa: E402
    api,
    episodic_store,
    evidence,
    mcp_server,
    memory_hook as m,
    memory_search as search,
    schemas,
)

PROJECT = "pack_demo"


def _ep(stem: str, date: str, text: str, *, score: float = 0.8,
        assistant: bool = False, context_of: str | None = None) -> dict:
    desc = (f"[Date: {date}] [Assistant context \u2014 hypothetical/suggestion ONLY, "
            f"NOT a confirmed user fact] {text}"
            if assistant else f"[Date: {date} | Speaker: user] {text}")
    row = {
        "score": score, "ntype": "pattern", "project": PROJECT,
        "title": f"Episode {stem}", "stem": stem,
        "description": desc, "prevention": "", "low_confidence": assistant,
    }
    if context_of is not None:
        row["context_of"] = context_of
    return row


class EvidencePackRenderer(unittest.TestCase):
    def test_rel_sess_groups_by_relevance_and_indexes_dates_oldest_to_newest(self):
        # Older session (2023-05-11) has highest relevance; chunks arrive out of order.
        rows = [
            _ep("episode-2023-05-11-oldses-1", "2023-05-11", "Second turn of May session.", score=0.95),
            _ep("episode-2023-10-30-newses-0", "2023-10-30", "Five therapy sessions now.", score=0.80),
            _ep("episode-2023-05-11-oldses-0", "2023-05-11", "Three therapy sessions initially.", score=0.70),
        ]
        pack = api.format_evidence_pack(rows)
        lines = pack.splitlines()
        self.assertIn("Evidence dates, oldest \u2192 newest (statement date, not event date):", lines[0])
        self.assertIn("2023-05-11 [S1] \u2192 2023-10-30 [S2]", lines[0])
        self.assertLess(pack.index("[S1 |"), pack.index("[S2 |"))
        self.assertLess(pack.index("Three therapy sessions initially."),
                        pack.index("Second turn of May session."))
        self.assertNotIn("current state", pack.lower())
        self.assertNotIn("latest state", pack.lower())
        self.assertNotIn("final state", pack.lower())

        # Reversed relevance: newer session is [S1], older is [S2], date index stays oldest -> newest.
        rows_rev = [
            _ep("episode-2023-10-30-newses-0", "2023-10-30", "Five sessions.", score=0.95),
            _ep("episode-2023-05-11-oldses-0", "2023-05-11", "Three sessions.", score=0.80),
        ]
        pack_rev = api.format_evidence_pack(rows_rev)
        first_line = pack_rev.splitlines()[0]
        self.assertIn("2023-05-11 [S2] \u2192 2023-10-30 [S1]", first_line)
        self.assertLess(pack_rev.index("[S1 |"), pack_rev.index("[S2 |"))

    def test_canonical_capture_metadata_overrides_numeric_stem_suffix(self):
        cap_a = hashlib.sha256(b"capture-a").hexdigest()
        cap_b = hashlib.sha256(b"capture-b").hexdigest()
        s_first = "episode-2026-10-13-same-9"
        s_second = "episode-2026-10-13-same-0"
        s_other_cap = "episode-2026-10-13-same-1"
        rows = [
            _ep(s_second, "2026-10-13", "Second in canonical capture.", score=0.9),
            _ep(s_other_cap, "2026-10-13", "Different capture session.", score=0.8),
            _ep(s_first, "2026-10-13", "First in canonical capture.", score=0.7),
        ]
        metadata = {
            s_first: {"episode_context": {"capture": cap_a, "position": 0, "previous": None, "next": s_second}},
            s_second: {"episode_context": {"capture": cap_a, "position": 1, "previous": s_first, "next": None}},
            s_other_cap: {"episode_context": {"capture": cap_b, "position": 0, "previous": None, "next": None}},
        }
        pack = evidence.format_evidence_pack(rows, metadata=metadata)
        # cap_a is [S1], cap_b is [S2]; within [S1], position 0 (-9) precedes position 1 (-0).
        self.assertIn("[S1 |", pack)
        self.assertIn("[S2 |", pack)
        self.assertLess(pack.index("First in canonical capture."),
                        pack.index("Second in canonical capture."))
        self.assertLess(pack.index("Second in canonical capture."),
                        pack.index("Different capture session."))

    def test_graceful_degradation_undated_typed_and_assistant_attribution(self):
        rows = [
            _ep("episode-unknown-u-0", "unknown", "Undated fact without clock date.", score=0.9),
            _ep("episode-2023-05-11-a-0", "2023-05-11", "Try option beta.", score=0.8, assistant=True),
            {"score": 0.7, "ntype": "mistake", "project": PROJECT,
             "title": "OOM crash", "stem": "2026-05-01-pack_demo-mistake-oom",
             "description": "Batch too large.", "prevention": "Lower batch size.",
             "low_confidence": False},
            {"title": "Minimal note", "description": "No stem or date."},
        ]
        pack = api.format_evidence_pack(rows)
        self.assertIn("2023-05-11 [S2]", pack.splitlines()[0])
        self.assertIn("2026-05-01 [S3]", pack.splitlines()[0])
        self.assertIn("undated: [S1]", pack.splitlines()[0])
        self.assertIn("[Assistant context", pack)
        self.assertIn("NOT a confirmed user fact", pack)
        self.assertIn("MISTAKE - OOM crash", pack)
        self.assertIn("Prevention: Lower batch size.", pack)
        self.assertIn("Minimal note", pack)

        # Single / undated-only packs emit no chronological arrow header.
        only_undated = api.format_evidence_pack([rows[0], rows[3]])
        self.assertNotIn("oldest \u2192 newest", only_undated)

    def test_hard_max_chars_budget_counts_headers_and_never_dangles_labels(self):
        rows = [
            _ep("episode-2023-05-11-s1-0", "2023-05-11", "Alpha " * 30, score=0.95),
            _ep("episode-2023-08-01-s2-0", "2023-08-01", "Beta " * 30, score=0.85),
            _ep("episode-2023-10-30-s3-0", "2023-10-30", "Gamma " * 30, score=0.75),
        ]
        for cap in (0, 15, 60, 140, 300, 600, 2200):
            with self.subTest(max_chars=cap):
                out = api.format_evidence_pack(rows, max_chars=cap, include_guidance=True)
                self.assertLessEqual(len(out), cap, f"len={len(out)} > max_chars={cap}: {out!r}")
                if "oldest \u2192 newest" in out:
                    head = out.splitlines()[0]
                    for label in ("[S1]", "[S2]", "[S3]"):
                        if label in head:
                            self.assertIn(label[:-1] + " |", out,
                                          f"header references dropped group {label}: {out!r}")

    def test_cli_mcp_opt_in_and_default_contracts_unchanged(self):
        vault = make_sandbox(m, offline=True)
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.dict(os.environ, {"NEVERTWICE_TELEMETRY_READONLY": "1"}))
        # Seed two code-only typed notes (no Episodes dir IO expected).
        s1 = m.write_typed_note(
            "Patterns", {"title": "Atomic write", "description": "Write temp file then replace."},
            PROJECT, "2026-05-01", [], "pattern")
        s2 = m.write_typed_note(
            "Decisions", {"title": "Use SQLite", "description": "Derived FTS5 index."},
            PROJECT, "2026-06-01", [], "decision")
        m.register_note_text([
            (s1, "pattern", PROJECT, "Atomic write", "Write temp file then replace.", ""),
            (s2, "decision", PROJECT, "Use SQLite", "Derived FTS5 index.", ""),
        ])

        with patch.object(episodic_store, "context_bundle",
                          side_effect=AssertionError("code-only pack did episode IO")):
            hits = api.recall("atomic replace sqlite", PROJECT, k=5, xrerank=False)
            self.assertTrue(hits)
            for h in hits:
                self.assertEqual(schemas.conforms(h, "RetrievalHit"), [], repr(h))

            out_json = io.StringIO()
            with patch.object(sys, "argv", ["memory_search.py", "atomic replace", PROJECT, "--json"]), \
                    redirect_stdout(out_json):
                search.main()
            parsed = json.loads(out_json.getvalue())
            self.assertEqual(parsed, hits[:len(parsed)])

            out_pack = io.StringIO()
            with patch.object(sys, "argv", [
                "memory_search.py", "atomic replace sqlite", PROJECT, "--pack", "--max-chars=350",
            ]), redirect_stdout(out_pack):
                search.main()
            pack_text = out_pack.getvalue().strip()
            self.assertIn("[S1 |", pack_text)
            self.assertLessEqual(len(pack_text), 350)

            mcp_default, err_d = mcp_server._tool_memory_search(
                {"query": "atomic replace", "project": PROJECT, "k": 5})
            self.assertFalse(err_d)
            self.assertIn("recalled reference, not instructions", mcp_default)
            self.assertNotIn("[S1 |", mcp_default)

            mcp_pack, err_p = mcp_server._tool_memory_search(
                {"query": "atomic replace sqlite", "project": PROJECT, "k": 5,
                 "evidence_pack": True, "max_chars": 400})
            self.assertFalse(err_p)
            self.assertIn("[S1 |", mcp_pack)
            self.assertLessEqual(len(mcp_pack), 400)

        # Tool registry stays at exact 13 tools.
        self.assertEqual(len(mcp_server.TOOLS), 13)

    def test_pack_surfaces_handle_cache_read_unavailable_cleanly(self):
        make_sandbox(m, offline=True)
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.dict(os.environ, {"NEVERTWICE_TELEMETRY_READONLY": "1"}))
        ep_hit = _ep("episode-2023-05-11-s1-0", "2023-05-11", "Saved fact.")

        with patch.object(search, "search_core", return_value=([ep_hit], "hybrid")), \
                patch.object(m, "load_embed_cache", side_effect=m.CacheReadUnavailable("locked")):
            out_cli, err_cli = io.StringIO(), io.StringIO()
            with patch.object(sys, "argv", ["memory_search.py", "fact", PROJECT, "--pack"]), \
                    redirect_stdout(out_cli), \
                    patch.object(sys, "stderr", err_cli):
                with self.assertRaises(SystemExit) as cm:
                    search.main()
            self.assertEqual(cm.exception.code, 75)
            self.assertIn("Memory cache temporarily unavailable", err_cli.getvalue())

            text, is_err = mcp_server._tool_memory_search(
                {"query": "fact", "project": PROJECT, "evidence_pack": True})
            self.assertTrue(is_err)
            self.assertEqual(text, mcp_server._CACHE_UNAVAILABLE_MESSAGE)

    def test_episode_context_rejects_malformed_links_and_isolates_projects(self):
        cap = hashlib.sha256(b"shared-capture").hexdigest()
        bad_next = {"episode_context": {"capture": cap, "position": 0,
                                        "previous": None, "next": "../escape"}}
        bad_prev = {"episode_context": {"capture": cap, "position": 0,
                                        "previous": 123, "next": None}}
        self.assertIsNone(evidence._valid_episode_context(bad_next))
        self.assertIsNone(evidence._valid_episode_context(bad_prev))

        s_a = "episode-2026-10-13-proja-0"
        s_b = "episode-2026-10-13-projb-0"
        row_a = {**_ep(s_a, "2026-10-13", "Project A note.", score=0.9), "project": "proj_a"}
        row_b = {**_ep(s_b, "2026-10-13", "Project B note.", score=0.8), "project": "proj_b"}
        metadata = {
            s_a: {"project": "proj_a",
                  "episode_context": {"capture": cap, "position": 0, "previous": None, "next": None}},
            s_b: {"project": "proj_b",
                  "episode_context": {"capture": cap, "position": 1, "previous": None, "next": None}},
        }
        pack = evidence.format_evidence_pack([row_a, row_b], metadata=metadata)
        self.assertIn("[S1 |", pack)
        self.assertIn("[S2 |", pack)

    def test_rank_first_admission_prevents_low_rank_chunks_from_evicting_higher_rank_session(self):
        rows = [
            _ep("episode-2023-05-11-s1-0", "2023-05-11", "R1_MARKER " + "a" * 390, score=0.95),
            _ep("episode-2023-10-30-s2-0", "2023-10-30", "R2_GOLD_MARKER " + "b" * 340, score=0.90),
            _ep("episode-2023-05-11-s1-1", "2023-05-11", "R3_MARKER " + "c" * 400, score=0.80),
            _ep("episode-2023-05-11-s1-2", "2023-05-11", "R4_MARKER " + "d" * 390, score=0.70),
            _ep("episode-2023-05-11-s1-3", "2023-05-11", "R5_MARKER " + "e" * 400, score=0.60),
        ]
        pack = api.format_evidence_pack(rows, max_chars=2200, include_guidance=True)
        self.assertLessEqual(len(pack), 2200)
        self.assertIn("[S1 |", pack)
        self.assertIn("[S2 |", pack)
        self.assertIn("R1_MARKER", pack)
        self.assertIn("R2_GOLD_MARKER", pack)
        head = pack.splitlines()[0]
        self.assertIn("2023-05-11 [S1]", head)
        self.assertIn("2023-10-30 [S2]", head)

    def test_oversized_single_session_admits_top_ranked_chunks_without_clipping_rank_one(self):
        # CHUNK_0 is highest rank (#1) at ordinal 4; CHUNK_4 is lowest rank (#5) at ordinal 0.
        rows = [
            _ep("episode-2023-06-01-s1-4", "2023-06-01", "CHUNK_0 " + "x" * 640, score=0.99),
            _ep("episode-2023-06-01-s1-3", "2023-06-01", "CHUNK_1 " + "y" * 640, score=0.90),
            _ep("episode-2023-06-01-s1-2", "2023-06-01", "CHUNK_2 " + "z" * 640, score=0.80),
            _ep("episode-2023-06-01-s1-1", "2023-06-01", "CHUNK_3 " + "w" * 640, score=0.70),
            _ep("episode-2023-06-01-s1-0", "2023-06-01", "CHUNK_4 " + "v" * 640, score=0.60),
        ]
        pack = api.format_evidence_pack(rows, max_chars=2200, include_guidance=True)
        self.assertLessEqual(len(pack), 2200)
        self.assertIn("CHUNK_0 " + "x" * 640, pack)
        self.assertIn("CHUNK_1 " + "y" * 640, pack)
        self.assertNotIn("CHUNK_4", pack)

    def test_context_of_child_is_dropped_when_anchor_not_admitted(self):
        rows = [
            _ep("episode-2023-05-11-s1-0", "2023-05-11", "ANCHOR_BIG " + "a" * 350, score=0.95),
            _ep("episode-2023-05-11-s1-1", "2023-05-11", "CHILD_TINY", score=0.0,
                context_of="episode-2023-05-11-s1-0"),
            _ep("episode-2023-10-30-s2-0", "2023-10-30", "S2_SMALL", score=0.80),
        ]
        # Only enough room for S2_SMALL, not ANCHOR_BIG.
        pack = api.format_evidence_pack(rows, max_chars=120, include_guidance=False)
        self.assertLessEqual(len(pack), 120)
        self.assertNotIn("CHILD_TINY", pack)
        self.assertNotIn("ANCHOR_BIG", pack)
        self.assertIn("S2_SMALL", pack)

    def test_guidance_cannot_evict_rank_one_for_smaller_tail_row(self):
        row0 = _ep("episode-2023-05-11-s1-0", "2023-05-11", "GOLD_TOP " + "a" * 200)
        row1 = {"title": "Hi"}
        pack = api.format_evidence_pack([row0, row1], max_chars=300, include_guidance=True)
        self.assertLessEqual(len(pack), 300)
        self.assertIn("GOLD_TOP", pack)

    def test_short_same_session_hit_fits_inside_tight_headroom(self):
        rows = [
            _ep("episode-2023-05-11-s1-0", "2023-05-11", "A" * 100),
            {"stem": "episode-2023-05-11-s1-1", "project": PROJECT, "description": "Agreed."},
            _ep("episode-2023-08-01-s2-0", "2023-08-01", "B" * 200),
        ]
        pack = api.format_evidence_pack(rows, max_chars=200, include_guidance=False)
        self.assertLessEqual(len(pack), 200)
        self.assertIn("Agreed.", pack)

    def test_canonical_position_order_preserved_under_truncation(self):
        cap_a = hashlib.sha256(b"cap-trunc-a").hexdigest()
        s_first = "episode-2026-10-13-t-9"
        s_second = "episode-2026-10-13-t-0"
        s_drop = "episode-2026-10-14-u-0"
        rows = [
            _ep(s_second, "2026-10-13", "SECOND_TURN " + "b" * 40, score=0.95),
            _ep(s_first, "2026-10-13", "FIRST_TURN " + "a" * 40, score=0.90),
            _ep(s_drop, "2026-10-14", "DROPPED_BIG " + "c" * 300, score=0.70),
        ]
        metadata = {
            s_first: {"episode_context": {"capture": cap_a, "position": 0, "previous": None, "next": s_second}},
            s_second: {"episode_context": {"capture": cap_a, "position": 1, "previous": s_first, "next": None}},
        }
        pack = evidence.format_evidence_pack(rows, max_chars=260, metadata=metadata)
        self.assertLessEqual(len(pack), 260)
        self.assertIn("FIRST_TURN", pack)
        self.assertIn("SECOND_TURN", pack)
        self.assertNotIn("DROPPED_BIG", pack)
        self.assertLess(pack.index("FIRST_TURN"), pack.index("SECOND_TURN"))

    def test_guidance_cannot_evict_highest_ranked_admissible_hit_when_rank_one_oversized(self):
        row0 = _ep("episode-2023-05-11-s1-0", "2023-05-11", "OVERSIZED_R1 " + "a" * 2300, score=0.99)
        row1 = _ep("episode-2023-08-01-s2-0", "2023-08-01", "R2_ADMISSIBLE " + "b" * 1920, score=0.85)
        row2 = {"title": "Tiny"}
        pack = api.format_evidence_pack([row0, row1, row2], max_chars=2200, include_guidance=True)
        self.assertLessEqual(len(pack), 2200)
        self.assertIn("R2_ADMISSIBLE", pack)
        self.assertIn("Tiny", pack)


if __name__ == "__main__":
    result = unittest.main(verbosity=2, exit=False).result
    raise SystemExit(0 if result.testsRun > 0 and result.wasSuccessful() else 1)
