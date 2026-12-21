"""Compound-day calendar semantics at the public resolver and real write boundary.

All expected dates are hand-derived literals. The external extractor is fixed;
temporal transformation, episode construction and canonical persistence are real.
"""
from __future__ import annotations

import copy
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import _env_guard  # noqa: F401,E402 - isolate before importing project modules
from _sandbox import make_sandbox  # noqa: E402
from nevertwice import episodic_store, memory_hook as m, temporal  # noqa: E402

DAY = "2024-03-01"
PROJECT = "compound_dates_fixture"
TRANSCRIPT = (
    "Rhea: Day before yesterday I mailed the cedar parcel.\n"
    "Omar: Day after tomorrow I will collect the amber ticket."
)
RESOLVED_TRANSCRIPT = (
    "Rhea: Day before yesterday [2024-02-28] I mailed the cedar parcel.\n"
    "Omar: Day after tomorrow [2024-03-03] I will collect the amber ticket."
)
EXPECTED_SOURCE_LINES = (
    "[Date: 2024-03-01 | Speaker: Rhea] Day before yesterday [2024-02-28] I mailed the cedar parcel.",
    "[Date: 2024-03-01 | Speaker: Omar] Day after tomorrow [2024-03-03] I will collect the amber ticket.",
)
EXTRACTION = {
    "project": PROJECT,
    "project_relevant": True,
    "session_summary": "Recorded the parcel handoff and ticket collection plan.",
    "patterns": [], "mistakes": [],
    "decisions": [{"title": "Parcel handoff", "description": "Day before yesterday I mailed the cedar parcel."}],
    "context_update": "", "tags": [],
}


def capture(mode):
    """One offline process_session, keeping source writes and source loading real."""
    vault = make_sandbox(m, offline=True)
    with patch.dict(os.environ, {"NEVERTWICE_EXTRACT_MODE": mode,
                                 "NEVERTWICE_PROFILE": "coding",
                                 "NEVERTWICE_EPISODIC_INDEX": "1"}), \
            patch.object(m, "PRINCIPLE_FIELD", False), \
            patch.object(m, "generate_json", return_value=copy.deepcopy(EXTRACTION)) as generated:
        success = m.process_session(
            "compound-dates-fixture", "D:/fixtures/compound-dates", "", "ingest", {},
            transcript_text=TRANSCRIPT, project_override=PROJECT,
            timestamp="2024-03-01T14:30:00+00:00", agent="fixture-agent")
    if not success:
        raise AssertionError("isolated process_session did not complete")
    if generated.call_count != 1:
        raise AssertionError(f"one supported extraction made {generated.call_count} extractor calls")
    return vault, generated.call_args.args[0], episodic_store.load(vault)


class TemporalCompoundDates(unittest.TestCase):
    def test_day_before_yesterday_resolves_the_entire_phrase_two_days_back(self):
        self.assertEqual(temporal.resolve_relative_dates("day before yesterday", DAY),
                         "day before yesterday [2024-02-28]")

    def test_day_after_tomorrow_resolves_the_entire_phrase_two_days_forward(self):
        self.assertEqual(temporal.resolve_relative_dates("day after tomorrow", DAY),
                         "day after tomorrow [2024-03-03]")

    def test_mixed_compound_and_single_day_expressions_get_one_correct_annotation_each(self):
        self.assertEqual(
            temporal.resolve_relative_dates(
                "day before yesterday; yesterday; tomorrow; day after tomorrow.", DAY),
            "day before yesterday [2024-02-28]; yesterday [2024-02-29]; "
            "tomorrow [2024-03-02]; day after tomorrow [2024-03-03].")

    def test_compound_case_and_spaces_or_tabs_are_preserved_exactly(self):
        cases = (
            ("DAY BEFORE YESTERDAY", "DAY BEFORE YESTERDAY [2024-02-28]"),
            ("Day  before\tYesterday", "Day  before\tYesterday [2024-02-28]"),
            ("day\tAFTER  tomorrow", "day\tAFTER  tomorrow [2024-03-03]"),
            ("day \t before \t yesterday", "day \t before \t yesterday [2024-02-28]"),
        )
        for text, expected in cases:
            with self.subTest(text=text):
                self.assertEqual(temporal.resolve_relative_dates(text, DAY), expected)

    def test_compound_dates_cross_month_year_and_leap_boundaries(self):
        cases = (
            ("day before yesterday", "2023-03-01", "day before yesterday [2023-02-27]"),
            ("day before yesterday", "2024-03-01", "day before yesterday [2024-02-28]"),
            ("day after tomorrow", "2024-02-28", "day after tomorrow [2024-03-01]"),
            ("day after tomorrow", "2023-02-28", "day after tomorrow [2023-03-02]"),
            ("day before yesterday", "2024-01-01", "day before yesterday [2023-12-30]"),
            ("day after tomorrow", "2024-12-31", "day after tomorrow [2025-01-02]"),
        )
        for text, anchor, expected in cases:
            with self.subTest(text=text, anchor=anchor):
                self.assertEqual(temporal.resolve_relative_dates(text, anchor), expected)

    def test_word_boundaries_do_not_consume_parts_of_unrelated_words(self):
        cases = (
            ("day before yesterdayish", "day before yesterdayish"),
            ("day after tomorrowland", "day after tomorrowland"),
            ("beforeyesterday aftertomorrow", "beforeyesterday aftertomorrow"),
            ("holiday before yesterday", "holiday before yesterday [2024-02-29]"),
            ("someday after tomorrow", "someday after tomorrow [2024-03-02]"),
            ("days before yesterday", "days before yesterday [2024-02-29]"),
        )
        for text, expected in cases:
            with self.subTest(text=text):
                self.assertEqual(temporal.resolve_relative_dates(text, DAY), expected)

    def test_existing_annotations_including_incorrect_legacy_dates_are_never_rewritten(self):
        cases = (
            "day before yesterday [2024-02-28]",
            "day before yesterday [2024-02-29]",
            "day after tomorrow [2024-03-03]",
            "day after tomorrow [2024-03-02]",
            "DAY  BEFORE\tYESTERDAY [legacy date]",
            "yesterday [2024-02-29]; tomorrow [2024-03-02]",
        )
        for text in cases:
            with self.subTest(text=text):
                self.assertEqual(temporal.resolve_relative_dates(text, DAY), text)
                self.assertEqual(temporal.resolve_relative_dates(text, "2031-12-31"), text)

    def test_a_second_resolution_does_not_stack_any_day_annotations(self):
        text = "Day before yesterday; yesterday; tomorrow; day after tomorrow."
        once = temporal.resolve_relative_dates(text, DAY)
        self.assertEqual(temporal.resolve_relative_dates(once, DAY), once)
        self.assertEqual(temporal.resolve_relative_dates(once, "2031-12-31"), once)

    def test_existing_ordinary_date_families_keep_their_established_results(self):
        cases = (
            ("yesterday", "2023-05-20", "yesterday [2023-05-19]"),
            ("tomorrow", "2023-05-31", "tomorrow [2023-06-01]"),
            ("2 weeks ago", "2023-01-05", "2 weeks ago [2022-12-22]"),
            ("3 days ago", "2023-05-20", "3 days ago [2023-05-17]"),
            ("last Monday", DAY, "last Monday [2024-02-26]"),
            ("next Monday", DAY, "next Monday [2024-03-04]"),
            ("last month", DAY, "last month [February 2024]"),
            ("next month", DAY, "next month [April 2024]"),
            ("last year", DAY, "last year [2023]"),
            ("2 years ago", DAY, "2 years ago [2022]"),
            ("last week", DAY, "last week [the week before 2024-03-01]"),
            ("next week", DAY, "next week [the week after 2024-03-01]"),
        )
        for text, anchor, expected in cases:
            with self.subTest(text=text, anchor=anchor):
                self.assertEqual(temporal.resolve_relative_dates(text, anchor), expected)

    def test_empty_text_missing_anchor_and_invalid_calendar_dates_are_unchanged(self):
        text = "day before yesterday and day after tomorrow"
        cases = (("", DAY), (None, DAY), (text, None), (text, ""),
                 (text, "not a day"), (text, "2024-13-01"), (text, "2023-02-29"))
        for source, anchor in cases:
            with self.subTest(source=source, anchor=anchor):
                self.assertEqual(temporal.resolve_relative_dates(source, anchor), source)

    def test_out_of_range_compounds_stay_whole_and_do_not_block_valid_neighbors(self):
        cases = (
            ("day before yesterday; tomorrow", "0001-01-01",
             "day before yesterday; tomorrow [0001-01-02]"),
            ("day before yesterday; tomorrow", "0001-01-02",
             "day before yesterday; tomorrow [0001-01-03]"),
            ("day after tomorrow; yesterday", "9999-12-30",
             "day after tomorrow; yesterday [9999-12-29]"),
            ("day after tomorrow; yesterday", "9999-12-31",
             "day after tomorrow; yesterday [9999-12-30]"),
        )
        for text, anchor, expected in cases:
            with self.subTest(text=text, anchor=anchor):
                try:
                    actual = temporal.resolve_relative_dates(text, anchor)
                except (OverflowError, ValueError) as exc:
                    self.fail(f"unrepresentable compound must be preserved, not raise {type(exc).__name__}")
                self.assertEqual(actual, expected)

    def test_out_of_range_single_day_offsets_are_preserved_with_valid_opposite_day(self):
        cases = (
            ("yesterday; tomorrow", "0001-01-01", "yesterday; tomorrow [0001-01-02]"),
            ("tomorrow; yesterday", "9999-12-31", "tomorrow; yesterday [9999-12-30]"),
        )
        for text, anchor, expected in cases:
            with self.subTest(text=text, anchor=anchor):
                try:
                    actual = temporal.resolve_relative_dates(text, anchor)
                except (OverflowError, ValueError) as exc:
                    self.fail(f"unrepresentable single-day offset must be preserved, not raise {type(exc).__name__}")
                self.assertEqual(actual, expected)

    def test_all_domain_extractor_receives_the_correct_whole_phrase_dates(self):
        _, prompt, _ = capture("all")
        self.assertIn(RESOLVED_TRANSCRIPT, prompt)
        self.assertNotIn("Day before yesterday [2024-02-29]", prompt)
        self.assertNotIn("Day after tomorrow [2024-03-02]", prompt)

    def test_canonical_episode_text_keeps_correct_event_dates_speakers_and_statement_day(self):
        vault, _, sources = capture("all")
        self.assertTrue(sources, "all-domain capture lost canonical episodes")
        for expected in EXPECTED_SOURCE_LINES:
            with self.subTest(expected=expected):
                matching = [row for row in sources.values() if expected in row["desc"]]
                self.assertTrue(matching, f"canonical evidence did not preserve {expected!r}")
                for row in matching:
                    path = vault / row["episode_source"]
                    self.assertEqual(row["project"], PROJECT)
                    self.assertTrue(path.is_file(), "source exists only in a derived index")
                    self.assertIn(expected, path.read_text(encoding="utf-8"))

    def test_explicit_code_mode_keeps_original_transcript_without_temporal_episodes(self):
        _, prompt, sources = capture("code")
        self.assertIn(TRANSCRIPT, prompt)
        self.assertNotIn(RESOLVED_TRANSCRIPT, prompt)
        self.assertEqual(sources, {}, "code mode unexpectedly created episodic evidence")


if __name__ == "__main__":
    result = unittest.main(verbosity=2, exit=False).result
    raise SystemExit(0 if result.testsRun > 0 and result.wasSuccessful() else 1)
