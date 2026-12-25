"""Strict TDD suite for unified unambiguous date parsing across temporal, store, API,
episodic capture, and metadata propagation in evidence-pack callers.

Hermetic and offline: zero LLM calls, zero network, isolated temp vault.
"""
from __future__ import annotations

import hashlib
import os
import sys
import unittest
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(HERE), str(ROOT)]
import _env_guard  # noqa: F401,E402
from _sandbox import make_sandbox  # noqa: E402
from nevertwice import api, episodic, memory_hook as m, temporal  # noqa: E402


class TemporalUnifiedDateParsing(unittest.TestCase):
    def test_iso_dates_and_timestamps_accepted(self):
        cases = [
            ("2023-05-20", datetime(2023, 5, 20, 0, 0), "2023-05-20", "2023-05-20T00:00:00"),
            ("  2023-05-20  ", datetime(2023, 5, 20, 0, 0), "2023-05-20", "2023-05-20T00:00:00"),
            ("2023-05-20T14:30", datetime(2023, 5, 20, 14, 30), "2023-05-20", "2023-05-20T14:30:00"),
            ("2023-05-20 14:30", datetime(2023, 5, 20, 14, 30), "2023-05-20", "2023-05-20T14:30:00"),
            ("2023-05-20T14:30:45", datetime(2023, 5, 20, 14, 30, 45), "2023-05-20", "2023-05-20T14:30:45"),
            ("2023-05-20T14:30:45.123", datetime(2023, 5, 20, 14, 30, 45, 123000),
             "2023-05-20", "2023-05-20T14:30:45.123000"),
            ("2023-05-20T14:30:45.123456Z",
             datetime(2023, 5, 20, 14, 30, 45, 123456, tzinfo=timezone.utc),
             "2023-05-20", "2023-05-20T14:30:45.123456+00:00"),
            ("2023-05-20T14:30:45.5+02:00",
             datetime(2023, 5, 20, 14, 30, 45, 500000, tzinfo=timezone(timedelta(hours=2))),
             "2023-05-20", "2023-05-20T14:30:45.500000+02:00"),
            ("2023-05-20T14:30:45-05:30",
             datetime(2023, 5, 20, 14, 30, 45, tzinfo=timezone(-timedelta(hours=5, minutes=30))),
             "2023-05-20", "2023-05-20T14:30:45-05:30"),
            ("2023-05-20T14:30Z",
             datetime(2023, 5, 20, 14, 30, tzinfo=timezone.utc),
             "2023-05-20", "2023-05-20T14:30:00+00:00"),
            ("2024-02-29", datetime(2024, 2, 29, 0, 0), "2024-02-29", "2024-02-29T00:00:00"),
            ("2023-05-20t09:15:00z",
             datetime(2023, 5, 20, 9, 15, 0, tzinfo=timezone.utc),
             "2023-05-20", "2023-05-20T09:15:00+00:00"),
        ]
        for raw, exp_dt, exp_day, exp_ts in cases:
            with self.subTest(raw=raw):
                self.assertEqual(temporal.parse_timestamp(raw), exp_dt)
                self.assertEqual(temporal.normalize_iso_day(raw), exp_day)
                self.assertEqual(temporal.normalize_iso_timestamp(raw), exp_ts)

    def test_slash_iso_and_lme_dates_accepted(self):
        cases = [
            ("2023/05/20", datetime(2023, 5, 20, 0, 0), "2023-05-20", "2023-05-20T00:00:00"),
            ("2023/05/20 14:30", datetime(2023, 5, 20, 14, 30), "2023-05-20", "2023-05-20T14:30:00"),
            ("2023/05/20 14:30:45", datetime(2023, 5, 20, 14, 30, 45), "2023-05-20", "2023-05-20T14:30:45"),
            ("2023/05/20 (Sat) 02:21", datetime(2023, 5, 20, 2, 21), "2023-05-20", "2023-05-20T02:21:00"),
            ("2023/05/20 (Sat) 02:21:09", datetime(2023, 5, 20, 2, 21, 9), "2023-05-20", "2023-05-20T02:21:09"),
            ("2023/05/20 (sat) 14:30", datetime(2023, 5, 20, 14, 30), "2023-05-20", "2023-05-20T14:30:00"),
            ("2023/05/20 (Mon) 14:30", datetime(2023, 5, 20, 14, 30), "2023-05-20", "2023-05-20T14:30:00"),
        ]
        for raw, exp_dt, exp_day, exp_ts in cases:
            with self.subTest(raw=raw):
                self.assertEqual(temporal.parse_timestamp(raw), exp_dt)
                self.assertEqual(temporal.normalize_iso_day(raw), exp_day)
                self.assertEqual(temporal.normalize_iso_timestamp(raw), exp_ts)

    def test_locomo_and_beam_dates_accepted(self):
        cases = [
            ("1:56 pm on 8 May, 2023", datetime(2023, 5, 8, 13, 56), "2023-05-08", "2023-05-08T13:56:00"),
            ("12:00 am on 01 January, 2024", datetime(2024, 1, 1, 0, 0), "2024-01-01", "2024-01-01T00:00:00"),
            ("12:30 PM on 15 June, 2023", datetime(2023, 6, 15, 12, 30), "2023-06-15", "2023-06-15T12:30:00"),
            ("May-08-2023", datetime(2023, 5, 8, 0, 0), "2023-05-08", "2023-05-08T00:00:00"),
            ("May-8-2023", datetime(2023, 5, 8, 0, 0), "2023-05-08", "2023-05-08T00:00:00"),
            ("February-29-2024", datetime(2024, 2, 29, 0, 0), "2024-02-29", "2024-02-29T00:00:00"),
        ]
        for raw, exp_dt, exp_day, exp_ts in cases:
            with self.subTest(raw=raw):
                self.assertEqual(temporal.parse_timestamp(raw), exp_dt)
                self.assertEqual(temporal.normalize_iso_day(raw), exp_day)
                self.assertEqual(temporal.normalize_iso_timestamp(raw), exp_ts)

    def test_invalid_ambiguous_and_garbage_strictly_rejected_never_today(self):
        bad_inputs = [
            None,
            "",
            "   ",
            12345,
            False,
            {},
            "2023-02-30",
            "2023-02-29",
            "2023-13-01",
            "2023/02/30",
            "2023/02/30 (Thu) 10:00",
            "2023/05/20 (Foo) 10:00",
            "05/06/2023",
            "12/31/2023",
            "5/6/2023",
            "05-06-2023",
            "2023-5-6",
            "2023-05-20T25:00:00",
            "2023-05-20T12:60:00",
            "2023-05-20T12:00:60",
            "2023-05-20T12:00:00.",
            "2023-05-20T12:00:00+25:00",
            "2023-05-20T12:00:00+02:60",
            "2023-05-20foo",
            "2023-05-20 garbage",
            "13:00 pm on 8 May, 2023",
            "0:30 am on 8 May, 2023",
            "1:56 pm on 30 February, 2023",
            "February-29-2023",
            "February-30-2023",
            "Foo-08-2023",
            "May-08-23",
            "yesterday",
            "March 1st",
            "unknown",
        ]
        for bad in bad_inputs:
            with self.subTest(bad=bad):
                self.assertIsNone(temporal.parse_timestamp(bad))
                self.assertIsNone(temporal.normalize_iso_day(bad))
                self.assertIsNone(temporal.normalize_iso_timestamp(bad))

    def test_resolve_relative_dates_and_stamp_accept_all_unambiguous_anchors(self):
        anchors = [
            ("2023/05/20", "2023-05-20", "2023-05-19"),
            ("2023/05/20 (Sat) 02:21", "2023-05-20", "2023-05-19"),
            ("1:56 pm on 20 May, 2023", "2023-05-20", "2023-05-19"),
            ("May-20-2023", "2023-05-20", "2023-05-19"),
            ("2023-05-20T14:30:00Z", "2023-05-20", "2023-05-19"),
        ]
        for anchor, day, yest in anchors:
            with self.subTest(anchor=anchor):
                self.assertEqual(
                    temporal.resolve_relative_dates("yesterday I ran", anchor),
                    f"yesterday [{yest}] I ran",
                )
                self.assertEqual(
                    temporal.stamp_date_anchor("Ran 5k", anchor),
                    f"Ran 5k [Date: {day}]",
                )

        for bad in ("2023-02-30", "05/06/2023", "2023-05-20foo", "yesterday"):
            with self.subTest(bad=bad):
                self.assertEqual(temporal.resolve_relative_dates("yesterday", bad), "yesterday")
                self.assertEqual(temporal.stamp_date_anchor("Ran 5k", bad), "Ran 5k")

    def test_engine_parse_iso_delegates_and_returns_aware_datetime(self):
        for raw, exp_day in [
            ("2023-05-20", "2023-05-20"),
            ("2023/05/20", "2023-05-20"),
            ("2023/05/20 (Sat) 14:30", "2023-05-20"),
            ("2023/05/20 14:30:45", "2023-05-20"),
            ("1:56 pm on 8 May, 2023", "2023-05-08"),
            ("May-08-2023", "2023-05-08"),
        ]:
            with self.subTest(raw=raw):
                dt = m._parse_iso(raw)
                self.assertIsNotNone(dt)
                self.assertIsNotNone(dt.tzinfo)
                self.assertEqual(dt.strftime("%Y-%m-%d"), exp_day)

        dt_z = m._parse_iso("2023-05-20T14:30:00.123Z")
        self.assertIsNotNone(dt_z)
        self.assertIsNotNone(dt_z.tzinfo)
        self.assertEqual(dt_z.microsecond, 123000)

        for bad in (None, "", "05/06/2023", "2023-02-30", "garbage"):
            with self.subTest(bad=bad):
                self.assertIsNone(m._parse_iso(bad))

    def test_capture_session_normalizes_unambiguous_dates_and_rejects_bad(self):
        seen = []

        def fake_ps(sid, cwd, path, trigger, db, run_log=None, agent=None, transcript_text=None,
                    project_override=None, timestamp=None):
            seen.append(timestamp)
            (run_log if run_log is not None else []).append(
                {"project": project_override, "patterns": 0, "mistakes": 0, "decisions": 0}
            )
            return True

        with ExitStack() as stack:
            stack.enter_context(patch.object(m, "llm_available", return_value=True))
            stack.enter_context(patch.object(m, "acquire_lock", return_value=True))
            stack.enter_context(patch.object(m, "release_lock"))
            stack.enter_context(patch.object(m, "load_processed", return_value={}))
            stack.enter_context(patch.object(m, "process_session", side_effect=fake_ps))
            for fn in ("rebuild_index", "archive_old_sessions", "archive_old_typed",
                       "prune_processed_db", "git_autocommit"):
                stack.enter_context(patch.object(m, fn))

            cases = [
                ("2026-03-01", "2026-03-01"),
                ("2023/05/20", "2023-05-20"),
                ("May-08-2023", "2023-05-08"),
                ("2023/05/20 (Sat) 02:21", "2023-05-20T02:21:00"),
                ("2023/05/20 14:30:45", "2023-05-20T14:30:45"),
                ("1:56 pm on 8 May, 2023", "2023-05-08T13:56:00"),
                ("2023-05-20T14:30:00Z", "2023-05-20T14:30:00+00:00"),
                ("2023-05-20T14:30:00.123+02:00", "2023-05-20T14:30:00.123000+02:00"),
            ]
            for raw, expected in cases:
                with self.subTest(raw=raw):
                    seen.clear()
                    api.capture_session("hello world", project="proj", date=raw)
                    self.assertEqual(seen, [expected])

            for bad in ("2023-02-30", "05/06/2023", "March 1st", "2023-05-20 garbage", ""):
                with self.subTest(bad=bad):
                    with self.assertRaises(ValueError) as ctx:
                        api.capture_session("hello world", project="proj", date=bad)
                    self.assertIn("ISO", str(ctx.exception))

    def test_resolve_episode_day_recovers_valid_headers_and_never_fabricates_today(self):
        cases = [
            ("Conversation from 2023-05-20:\nuser: hi", ("2023-05-20", True)),
            ("Conversation from 2023/05/20:\nuser: hi", ("2023-05-20", True)),
            ("Conversation from 2023/05/20 (Sat) 02:21:\nuser: hi", ("2023-05-20", True)),
            ("Conversation from 1:56 pm on 8 May, 2023:\nuser: hi", ("2023-05-08", True)),
            ("Conversation from May-08-2023:\nuser: hi", ("2023-05-08", True)),
            ("Conversation from 2023-02-30:\nuser: hi", ("unknown", False)),
            ("Conversation from 05/06/2023:\nuser: hi", ("unknown", False)),
            ("user: no date here", ("unknown", False)),
        ]
        for body, expected in cases:
            with self.subTest(body=body):
                self.assertEqual(m._resolve_episode_day(None, body, episodic), expected)

        dt = m._parse_iso("2023/05/20 (Sat) 02:21")
        self.assertEqual(m._resolve_episode_day(dt, "user: hi", episodic), ("2023-05-20", True))

    def test_session_recall_propagates_embed_cache_metadata_for_episodes(self):
        make_sandbox(m, offline=True)
        cap_a = hashlib.sha256(b"cap-session-recall").hexdigest()
        s_first = "episode-2026-10-13-same-9"
        s_second = "episode-2026-10-13-same-0"
        hits = [
            {"score": 0.95, "ntype": "pattern", "project": "p", "title": "Second",
             "stem": s_second, "description": "[Date: 2026-10-13 | Speaker: user] SECOND_BETA alpha",
             "prevention": ""},
            {"score": 0.90, "ntype": "pattern", "project": "p", "title": "First",
             "stem": s_first, "description": "[Date: 2026-10-13 | Speaker: user] FIRST_ALPHA alpha",
             "prevention": ""},
        ]
        meta = {
            s_first: {"episode_context": {"capture": cap_a, "position": 0, "previous": None, "next": s_second}},
            s_second: {"episode_context": {"capture": cap_a, "position": 1, "previous": s_first, "next": None}},
        }
        with patch.dict(os.environ, {"NEVERTWICE_TELEMETRY_READONLY": "1"}), \
                patch.object(api, "recall", return_value=hits), \
                patch.object(m, "load_embed_cache", return_value=meta) as load_spy:
            res = api.session_recall(
                "alpha", project="p", k=5, max_chars=2000, compact=False, coverage_gate=False
            )
        self.assertFalse(res["abstained"])
        load_spy.assert_called_once()
        self.assertLess(res["text"].index("FIRST_ALPHA"), res["text"].index("SECOND_BETA"))

        # Non-episode hits must not trigger embed cache loading.
        code_hits = [
            {"score": 0.9, "ntype": "pattern", "project": "p", "title": "Atomic write",
             "stem": "2026-10-13-p-pattern-atomic", "description": "Use os.replace alpha.",
             "prevention": ""},
        ]
        with patch.dict(os.environ, {"NEVERTWICE_TELEMETRY_READONLY": "1"}), \
                patch.object(api, "recall", return_value=code_hits), \
                patch.object(m, "load_embed_cache",
                             side_effect=AssertionError("code-only session_recall loaded embed cache")):
            res_code = api.session_recall(
                "alpha", project="p", k=5, max_chars=2000, compact=False, coverage_gate=False
            )
        self.assertFalse(res_code["abstained"])


if __name__ == "__main__":
    result = unittest.main(verbosity=2, exit=False).result
    raise SystemExit(0 if result.testsRun > 0 and result.wasSuccessful() else 1)
