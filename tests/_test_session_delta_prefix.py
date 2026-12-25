"""TDD tests for TRIZ X2 static-prefix + compact dynamic delta split in session_delta.py
and additive api.coding_session_recall() integration.
"""
from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(HERE), str(ROOT)]
import _env_guard  # noqa: F401,E402

from nevertwice import session_delta as sd  # noqa: E402


class SessionDeltaStaticPrefixTests(unittest.TestCase):
    def _sample_hits(self, n: int = 1) -> list[dict]:
        hits = [
            {
                "stem": "2026-12-01-proj-mistake-naive-datetime",
                "ntype": "mistake",
                "title": "TypeError in clock.py: datetime.now()",
                "description": "Naive datetime subtraction crashed parse_deadline in src/clock.py",
                "prevention": "Use datetime.now(timezone.utc) instead of datetime.now()",
            },
            {
                "stem": "2026-12-02-proj-mistake-float-money",
                "ntype": "mistake",
                "title": "Rounding drift in billing.py: float()",
                "description": "Binary float accumulation drifted totals by 1 cent in billing.py",
                "prevention": "Use Decimal for monetary calculations",
            },
        ]
        return hits[:n]

    def test_static_prefix_is_byte_stable_and_bounded(self):
        ast_map = "[AST Graph] src/clock.py\n- L9: def parse_deadline(raw: str) -> str\n"
        rules = "- Pure Python stdlib only.\n- Always pass encoding='utf-8'.\n"

        p1 = sd.build_static_prefix(ast_map, rules, max_chars=500)
        p2 = sd.build_static_prefix(ast_map.replace("\n", "\r\n"), rules + "   \n", max_chars=500)
        self.assertEqual(p1, p2)
        self.assertIn("[Static context]", p1)
        self.assertIn("parse_deadline", p1)
        self.assertIn("encoding='utf-8'", p1)
        self.assertLessEqual(len(p1), 500)
        self.assertEqual(
            sd.hash_static_prefix(p1),
            hashlib.sha256(p1.encode("utf-8")).hexdigest(),
        )

        # Strict cap honored
        tiny = sd.build_static_prefix(ast_map, rules, max_chars=40)
        self.assertLessEqual(len(tiny), 40)
        # Empty inputs -> empty prefix
        self.assertEqual(sd.build_static_prefix("", "", max_chars=500), "")
        self.assertEqual(sd.hash_static_prefix(""), "")

    def test_split_coding_injection_prefix_stable_and_delta_only_on_change(self):
        ledger = sd.SessionDeltaLedger("s_prefix_test")
        ast_v1 = "[AST Graph] src/clock.py\n- L9: def parse_deadline(raw: str) -> str"
        rules = "- Run pytest after edits."
        h1 = self._sample_hits(1)
        h12 = self._sample_hits(2)

        # Turn 1: emits static prefix + first episodic delta
        r1 = sd.split_coding_injection(
            h1, ledger=ledger, ast_map=ast_v1, repo_rules=rules,
            static_max_chars=600, delta_max_chars=500, total_max_chars=1200,
        )
        self.assertTrue(r1["static_changed"])
        self.assertEqual(r1["static_to_send"], r1["static_prefix"])
        self.assertIn("parse_deadline", r1["static_prefix"])
        self.assertIn("datetime.now()", r1["dynamic_delta"])
        self.assertEqual(len(r1["delivered_stems"]), 1)
        self.assertLessEqual(r1["chars"], 1200)

        # Turn 2: unchanged repo & same hits -> static prefix BYTE-IDENTICAL, delta empty!
        r2 = sd.split_coding_injection(
            h1, ledger=ledger, ast_map=ast_v1, repo_rules=rules,
            static_max_chars=600, delta_max_chars=500, total_max_chars=1200,
        )
        self.assertEqual(r2["static_prefix"], r1["static_prefix"])
        self.assertEqual(r2["static_prefix_hash"], r1["static_prefix_hash"])
        self.assertFalse(r2["static_changed"])
        self.assertEqual(r2["static_to_send"], "")
        self.assertEqual(r2["dynamic_delta"], "")
        self.assertEqual(r2["delivered_stems"], [])
        self.assertEqual(r2["skipped_seen"], 1)

        # Turn 3: unchanged repo, ONE new hit -> static STILL byte-identical, delta has ONLY new hit!
        r3 = sd.split_coding_injection(
            h12, ledger=ledger, ast_map=ast_v1, repo_rules=rules,
            static_max_chars=600, delta_max_chars=500, total_max_chars=1200,
        )
        self.assertEqual(r3["static_prefix"], r1["static_prefix"])
        self.assertFalse(r3["static_changed"])
        self.assertEqual(r3["static_to_send"], "")
        self.assertIn("billing.py", r3["dynamic_delta"])
        self.assertNotIn("datetime.now()", r3["dynamic_delta"])
        self.assertEqual(r3["delivered_stems"], ["2026-12-02-proj-mistake-float-money"])
        self.assertEqual(r3["skipped_seen"], 1)

        # Turn 4: repo AST changed -> static_changed=True, static_to_send updated, delta empty!
        ast_v2 = ast_v1 + "\n- L15: def format_delta(s: str) -> str"
        r4 = sd.split_coding_injection(
            h12, ledger=ledger, ast_map=ast_v2, repo_rules=rules,
            static_max_chars=600, delta_max_chars=500, total_max_chars=1200,
        )
        self.assertTrue(r4["static_changed"])
        self.assertNotEqual(r4["static_prefix"], r1["static_prefix"])
        self.assertEqual(r4["static_to_send"], r4["static_prefix"])
        self.assertIn("format_delta", r4["static_prefix"])
        self.assertEqual(r4["dynamic_delta"], "")

    def test_total_max_chars_strictly_caps_combined_payload(self):
        ast_map = "[AST Graph] src/big.py\n" + "\n".join(
            f"- L{i}: def helper_function_number_{i}(alpha: int, beta: str) -> bool" for i in range(1, 40)
        )
        rules = "- Always preserve existing signatures and avoid mutable default arguments."
        hits = self._sample_hits(2)
        for total in (120, 300, 600, 1200):
            res = sd.split_coding_injection(
                hits, ast_map=ast_map, repo_rules=rules,
                static_max_chars=900, delta_max_chars=900, total_max_chars=total,
            )
            self.assertLessEqual(len(res["combined"]), total, f"combined exceeded {total}: {len(res['combined'])}")
            self.assertEqual(res["chars"], len(res["combined"]))

    def test_ledger_persists_static_prefix_hash_and_stays_legacy_compatible(self):
        with tempfile.TemporaryDirectory() as td:
            state_fp = Path(td) / "sid.json"
            # Legacy file with no static_prefix_hash loads cleanly
            state_fp.write_text(json.dumps({"injected": ["stem-a"], "count": 2}), encoding="utf-8")
            led = sd.SessionDeltaLedger("sid", state_path=state_fp)
            self.assertEqual(led.delivered_stems, {"stem-a"})
            self.assertEqual(led.turns, 2)
            self.assertEqual(led.static_prefix_hash, "")

            # Record static prefix hash -> persists and reloads
            self.assertTrue(led.record_static_prefix("abc123"))
            self.assertFalse(led.record_static_prefix("abc123"))
            led2 = sd.SessionDeltaLedger("sid", state_path=state_fp)
            self.assertEqual(led2.static_prefix_hash, "abc123")
            self.assertEqual(led2.delivered_stems, {"stem-a"})

            # Reset clears hash too
            led2.reset()
            self.assertEqual(led2.static_prefix_hash, "")
            self.assertEqual(led2.snapshot()["static_prefix_hash"], "")

    def test_api_coding_session_recall_splits_prefix_and_delta_without_double_counting(self):
        from unittest.mock import patch
        from nevertwice import api

        hits = self._sample_hits(2)
        ledger = sd.SessionDeltaLedger("api_split_test")
        ast_map = "[AST Graph] src/clock.py\n- L9: def parse_deadline(raw: str) -> str"
        rules = "- Pure stdlib."
        with patch.object(api, "recall", return_value=hits):
            r1 = api.coding_session_recall(
                "fix parse_deadline in src/clock.py",
                project="proj",
                ledger=ledger,
                ast_map=ast_map,
                repo_rules=rules,
                static_max_chars=600,
                delta_max_chars=500,
                total_max_chars=1200,
            )
            self.assertFalse(r1["abstained"])
            self.assertEqual(r1["reason"], "ok")
            self.assertTrue(r1["static_changed"])
            self.assertIn("parse_deadline", r1["static_prefix"])
            self.assertIn("clock.py", r1["dynamic_delta"])
            self.assertEqual(r1["skipped_seen"], 0)
            self.assertEqual(ledger.skipped_duplicates, 0)

            # Second turn with same query + unseen irrelevant billing hit:
            # static byte-identical, skipped_seen==1, reason=='coverage_abstain'
            r2 = api.coding_session_recall(
                "fix parse_deadline in src/clock.py",
                project="proj",
                ledger=ledger,
                ast_map=ast_map,
                repo_rules=rules,
                static_max_chars=600,
                delta_max_chars=500,
                total_max_chars=1200,
            )
            self.assertEqual(r2["static_prefix"], r1["static_prefix"])
            self.assertFalse(r2["static_changed"])
            self.assertEqual(r2["static_to_send"], "")
            self.assertEqual(r2["dynamic_delta"], "")
            self.assertTrue(r2["abstained"])
            self.assertEqual(r2["reason"], "coverage_abstain")
            self.assertEqual(r2["skipped_seen"], 1)
            self.assertEqual(ledger.skipped_duplicates, 1)

        # Third turn where only already-delivered relevant hit exists: reason=='all_seen'
        with patch.object(api, "recall", return_value=self._sample_hits(1)):
            r3 = api.coding_session_recall(
                "fix parse_deadline in src/clock.py",
                project="proj",
                ledger=ledger,
                ast_map=ast_map,
                repo_rules=rules,
                static_max_chars=600,
                delta_max_chars=500,
                total_max_chars=1200,
            )
            self.assertEqual(r3["static_prefix"], r1["static_prefix"])
            self.assertFalse(r3["static_changed"])
            self.assertEqual(r3["dynamic_delta"], "")
            self.assertTrue(r3["abstained"])
            self.assertEqual(r3["reason"], "all_seen")
            self.assertEqual(r3["skipped_seen"], 1)
            self.assertEqual(ledger.skipped_duplicates, 2)


if __name__ == "__main__":
    _res = unittest.main(exit=False)
    sys.exit(0 if _res.result.wasSuccessful() else 1)
