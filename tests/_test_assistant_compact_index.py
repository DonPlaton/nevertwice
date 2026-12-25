"""Strict TDD tests for A3.1: compact assistant role tag at index time and framing at render time.

Hermetic and offline: zero LLM calls, zero network, isolated temp vault.
"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(HERE), str(ROOT)]
import _env_guard  # noqa: F401,E402
from _sandbox import make_sandbox  # noqa: E402
from nevertwice import api, episodic_store, evidence, memory_hook as m  # noqa: E402

DAY = "2026-10-12"
PROJECT = "compact_asst"
LEGACY_TAG = (
    "[Assistant context \u2014 hypothetical/suggestion ONLY, NOT a confirmed "
    "user fact; use ONLY if asked about assistant suggestions/hypotheticals, "
    "otherwise treat as unprovided/unanswerable]"
)
COMPACT_TAG = "[Assistant context \u2014 NOT a confirmed user fact]"
BARE_TAG = "[Assistant context]"


class AssistantCompactIndex(unittest.TestCase):
    def setUp(self):
        self.vault = make_sandbox(m, offline=True)

    def _capture_episodic(self, session_id: str, transcript: str):
        with patch.dict(os.environ, {
            "NEVERTWICE_EXTRACT_MODE": "episodic",
            "NEVERTWICE_EPISODIC_INDEX": "1",
            "NEVERTWICE_TELEMETRY_READONLY": "1",
        }):
            res = api.capture_session(
                transcript, project=PROJECT, session_id=session_id,
                date=DAY, embed=False,
            )
        self.assertTrue(res["stored"])
        return episodic_store.load(self.vault)

    def test_indexed_assistant_chunk_uses_compact_tag_not_176char_boilerplate(self):
        reply = "Try using a ceramic pour-over dripper with a gooseneck kettle."
        sources = self._capture_episodic(
            "compact-idx-1",
            f"user: I want better morning coffee.\nassistant: {reply}",
        )
        asst = [r for r in sources.values() if "[Assistant context" in r["desc"]]
        user = [r for r in sources.values() if "Speaker: user" in r["desc"]]
        self.assertEqual(len(asst), 1)
        self.assertEqual(len(user), 1)
        desc = asst[0]["desc"]
        self.assertTrue(desc.startswith(f"[Date: {DAY}] {COMPACT_TAG} "), desc)
        self.assertIn(reply, desc)
        self.assertNotIn("hypothetical/suggestion ONLY", desc)
        self.assertNotIn("use ONLY if asked", desc)
        self.assertNotIn("otherwise treat as unprovided/unanswerable", desc)
        self.assertNotIn("Speaker: user", desc)
        self.assertLess(asst[0]["confidence"], user[0]["confidence"])
        self.assertEqual(asst[0]["confidence"], 0.55)
        self.assertLess(len(desc) - len(reply), 80, desc)

    def test_evidence_helpers_handle_bare_compact_and_legacy_assistant_tags(self):
        body = "Consider the cedar shelf option with brass brackets."
        for tag in (BARE_TAG, COMPACT_TAG, LEGACY_TAG):
            with self.subTest(tag_len=len(tag)):
                rec = {"desc": f"[Date: {DAY}] {tag} {body}"}
                self.assertTrue(evidence.is_hypothetical_entry(rec))
                self.assertEqual(evidence.source_body(rec), body)

        # User turn quoting [Assistant context] stays confirmed user evidence.
        quoted_body = f"The parser marker is {BARE_TAG} in logs."
        user_rec = {"desc": f"[Date: {DAY} | Speaker: user] {quoted_body}"}
        self.assertFalse(evidence.is_hypothetical_entry(user_rec))
        self.assertEqual(evidence.source_body(user_rec), quoted_body)

    def test_evidence_pack_render_time_framing_warns_for_all_assistant_forms(self):
        body = "Maybe try batching writes every 500ms."
        for idx, tag in enumerate((BARE_TAG, COMPACT_TAG, LEGACY_TAG)):
            with self.subTest(tag_len=len(tag)):
                hit = {
                    "score": 0.9, "ntype": "pattern", "project": PROJECT,
                    "title": f"Episode {idx}",
                    "stem": f"episode-{DAY}-pack-{idx}",
                    "description": f"[Date: {DAY}] {tag} {body}",
                    "prevention": "", "low_confidence": True,
                }
                pack = evidence.format_evidence_pack([hit])
                self.assertIn("[Assistant context", pack)
                self.assertIn("suggestion/hypothetical", pack)
                self.assertIn("NOT a confirmed user fact", pack)
                self.assertIn(body, pack)
                self.assertNotIn("otherwise treat as unprovided/unanswerable", pack)

        # Strict max_chars still holds even when a bare compact tag expands at render time.
        bare_hit = {
            "score": 0.9, "ntype": "pattern", "project": PROJECT,
            "title": "Episode bare", "stem": f"episode-{DAY}-cap-0",
            "description": f"[Date: {DAY}] {BARE_TAG} " + ("x" * 200),
            "prevention": "", "low_confidence": True,
        }
        for cap in (40, 100, 160):
            with self.subTest(max_chars=cap):
                out = evidence.format_evidence_pack([bare_hit], max_chars=cap)
                self.assertLessEqual(len(out), cap)

    def test_pack_and_injection_leave_quoted_body_markers_untouched(self):
        quoted_user = f"Remember that {BARE_TAG} is just a log token."
        user_hit = {
            "score": 0.9, "ntype": "pattern", "project": PROJECT,
            "title": "Episode u", "stem": f"episode-{DAY}-u-0",
            "description": f"[Date: {DAY} | Speaker: user] {quoted_user}",
            "prevention": "", "low_confidence": False,
        }
        user_pack = evidence.format_evidence_pack([user_hit])
        self.assertIn(quoted_user, user_pack)
        self.assertNotIn("suggestion/hypothetical", user_pack)

        quoted_asst = f"You can match {BARE_TAG} with a regex."
        asst_hit = {
            "score": 0.8, "ntype": "pattern", "project": PROJECT,
            "title": "Episode a", "stem": f"episode-{DAY}-a-0",
            "description": f"[Date: {DAY}] {BARE_TAG} {quoted_asst}",
            "prevention": "", "low_confidence": True,
        }
        asst_pack = evidence.format_evidence_pack([asst_hit])
        self.assertIn("suggestion/hypothetical", asst_pack)
        self.assertIn(quoted_asst, asst_pack)

        # Hook snippet (_injection_note) also compacts bare, compact, and legacy outer tags.
        for idx, tag in enumerate((BARE_TAG, COMPACT_TAG, LEGACY_TAG)):
            with self.subTest(hook_tag_len=len(tag)):
                stem = f"episode-{DAY}-hk-{idx}"
                desc = f"[Date: {DAY}] {tag} {quoted_asst}"
                episodic_store.persist(
                    self.vault, f"hk-sess-{idx}", PROJECT,
                    [(stem, "pattern", PROJECT, f"Episode hk {idx}", desc, "", 0.55)],
                    {},
                )
                _, snip = m._injection_note({
                    "stem": stem, "ntype": "pattern", "project": PROJECT,
                    "episode_project": PROJECT, "title": f"Episode hk {idx}",
                    "episode_assistant": True,
                })
                self.assertLessEqual(len(snip), 220)
                self.assertTrue(snip.startswith(f"[Date: {DAY}] {COMPACT_TAG} "), snip)
                self.assertIn(quoted_asst, snip)
                self.assertNotIn("otherwise treat as unprovided/unanswerable", snip)


if __name__ == "__main__":
    result = unittest.main(verbosity=2, exit=False).result
    raise SystemExit(0 if result.testsRun > 0 and result.wasSuccessful() else 1)
