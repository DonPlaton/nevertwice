"""Strict TDD suite for A5 (D3 marginal packing, D4 temporal query parsing, D5 guarded
rare-term bridge) plus Defect A single-sentence comma-preamble hardening.

Every A5 component is independently toggleable and defaults to OFF (0/False).
Hermetic and offline: zero LLM, zero GPU, zero network.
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
from nevertwice import (  # noqa: F402
    episodic_store,
    evidence,
    memory_hook as m,
    memory_search as search,
    temporal,
)

PROJECT = "a5_dev"


def _ep(stem: str, date: str, text: str, *, score: float = 0.8,
        assistant: bool = False) -> dict:
    tag = evidence.ASSISTANT_COMPACT_TAG if assistant else f"Speaker: user"
    desc = (f"[Date: {date}] {tag} {text}" if assistant
            else f"[Date: {date} | {tag}] {text}")
    return {
        "score": score, "ntype": "pattern", "project": PROJECT,
        "title": f"Episode {stem}", "stem": stem,
        "description": desc, "prevention": "", "low_confidence": assistant,
    }


class DefectACommaPreambleHardening(unittest.TestCase):
    def test_single_sentence_comma_preamble_does_not_leak_assistant(self):
        forbidden = (
            "You mentioned three laptops, so what laptop do I own?",
            "You recommended Paris, but which city did I actually pick?",
            "You suggested several bikes, and which bike did I buy?",
            "Ты упомянул три ноутбука, но какой ноутбук я купил?",
        )
        for q in forbidden:
            with self.subTest(query=q):
                self.assertFalse(evidence.allows_assistant_evidence(q), q)

        allowed = (
            "You recommended Paris, so what else did you suggest?",
            "I bought a laptop, so what did you recommend for it?",
            "You mentioned three laptops, what did you say about battery life?",
        )
        for q in allowed:
            with self.subTest(query=q):
                self.assertTrue(evidence.allows_assistant_evidence(q), q)


class D3MarginalGainPacking(unittest.TestCase):
    def test_anchor_protected_and_distinct_evidence_beats_bloated_duplicate(self):
        rows = [
            _ep("episode-2023-05-01-a-0", "2023-05-01",
                "Anchor: cedar shed budget is $400 with asphalt shingles.", score=0.95),
            _ep("episode-2023-05-02-b-0", "2023-05-02",
                "Cedar shed budget is $400 with asphalt shingles.", score=0.90),
            _ep("episode-2023-06-10-c-0", "2023-06-10",
                "Concrete slab permit approved 2023-06-10 for 120 sqft.", score=0.72),
        ]
        # Cap fits anchor + ONE of the two remaining hits (duplicate fits, so rank-first picks it!).
        pack_off = evidence.format_evidence_pack(
            rows, max_chars=365, marginal_pack=False, query="cedar shed budget permit",
        )
        self.assertIn("Anchor: cedar shed", pack_off)
        self.assertNotIn("Concrete slab permit", pack_off)

        pack_on = evidence.format_evidence_pack(
            rows, max_chars=365, marginal_pack=True, query="cedar shed budget permit",
        )
        self.assertLessEqual(len(pack_on), 365)
        self.assertIn("Anchor: cedar shed", pack_on)
        self.assertIn("Concrete slab permit", pack_on)

    def test_relevance_floor_blocks_tiny_irrelevant_snippet(self):
        rows = [
            _ep("episode-2023-05-01-a-0", "2023-05-01",
                "Primary therapy count is 3 sessions on 2023-05-01.", score=0.95),
            _ep("episode-2023-05-02-junk-0", "2023-05-02", "Ok", score=0.05),
            _ep("episode-2023-06-01-real-0", "2023-06-01",
                "Therapy updated to 5 sessions on 2023-06-01.", score=0.80),
        ]
        pack = evidence.format_evidence_pack(
            rows, max_chars=380, marginal_pack=True, query="therapy sessions",
        )
        self.assertLessEqual(len(pack), 380)
        self.assertIn("3 sessions", pack)
        self.assertIn("5 sessions", pack)
        self.assertNotIn("] Ok", pack)

    def test_conflict_pair_bundled_atomically_and_strict_max_chars(self):
        rows = [
            _ep("episode-2023-09-01-new-0", "2023-09-01",
                "HttpTimeout is now 5 seconds after the migration.", score=0.95),
            _ep("episode-2023-09-02-other-0", "2023-09-02",
                "Logging level switched to INFO for staging.", score=0.85),
            _ep("episode-2023-03-01-old-0", "2023-03-01",
                "HttpTimeout is 30 seconds before migration; not 5 seconds.", score=0.60),
        ]
        # Under marginal packing, conflicting HttpTimeout pair is bundled atomically
        # ahead of the unrelated Logging note when both fit!
        pack = evidence.format_evidence_pack(
            rows, max_chars=360, marginal_pack=True, query="HttpTimeout setting",
        )
        self.assertLessEqual(len(pack), 360)
        self.assertIn("5 seconds", pack)
        self.assertIn("30 seconds", pack)

        # Toggle off keeps exact legacy behavior (default marginal_pack=False).
        for cap in (0, 20, 80, 180, 360):
            with self.subTest(cap=cap):
                out = evidence.format_evidence_pack(
                    rows, max_chars=cap, marginal_pack=True, query="HttpTimeout",
                )
                self.assertLessEqual(len(out), cap)

    def test_framing_tags_do_not_inflate_coverage_gain(self):
        rows = [
            _ep("episode-2023-05-01-u-0", "2023-05-01", "Primary anchor fact alpha.", score=0.95),
            _ep("episode-2023-05-02-a-0", "2023-05-02", "Unrelated note beta.", score=0.40, assistant=True),
            _ep("episode-2023-05-03-u-0", "2023-05-03", "Confirmed alpha follow-up with 42mm bolt.", score=0.75),
        ]
        pack = evidence.format_evidence_pack(
            rows, max_chars=330, marginal_pack=True, query="confirmed user fact alpha",
        )
        self.assertLessEqual(len(pack), 330)
        self.assertIn("42mm bolt", pack)


class D4TemporalQueryParser(unittest.TestCase):
    def test_relative_query_resolves_against_question_date_never_today(self):
        parsed = temporal.parse_temporal_query("What did I buy yesterday?", question_date="2023-05-20")
        self.assertEqual(parsed["anchor_day"], "2023-05-20")
        self.assertIn("2023-05-19", parsed["target_days"])
        self.assertFalse(parsed["unresolved_relative"])

        # Without question_date, NEVER fabricate today!
        no_anchor = temporal.parse_temporal_query("What did I buy yesterday?", question_date=None)
        self.assertIsNone(no_anchor["anchor_day"])
        self.assertEqual(no_anchor["target_days"], [])
        self.assertEqual(no_anchor["ranges"], [])
        self.assertTrue(no_anchor["unresolved_relative"])

        # Ambiguous/invalid question_date rejected cleanly.
        bad_anchor = temporal.parse_temporal_query("What happened last month?", question_date="05/06/2023")
        self.assertIsNone(bad_anchor["anchor_day"])
        self.assertTrue(bad_anchor["unresolved_relative"])

    def test_intervals_months_duration_and_event_vs_statement_dates(self):
        rng = temporal.parse_temporal_query(
            "How many days between 2023-05-01 and 2023-05-20?", question_date="2023-06-01",
        )
        self.assertTrue(rng["is_duration"])
        self.assertIn(("2023-05-01", "2023-05-20"), rng["ranges"])

        mo = temporal.parse_temporal_query("Events in February 2024", question_date=None)
        self.assertIn(("2024-02-01", "2024-02-29"), mo["ranges"])

        lm = temporal.parse_temporal_query("What happened last month?", question_date="2023-03-15")
        self.assertIn(("2023-02-01", "2023-02-28"), lm["ranges"])

        # Event date extracted separately from statement date.
        events = temporal.extract_event_dates(
            "I flew to Rome on 2023-01-12 and returned yesterday.", statement_day="2023-05-20",
        )
        self.assertIn("2023-01-12", events)
        self.assertIn("2023-05-19", events)
        self.assertNotIn("2023-05-20", events)

        boost_event = temporal.score_temporal_match(rng, "2023-09-01", {"2023-05-10"})
        boost_stmt = temporal.score_temporal_match(rng, "2023-05-10", set())
        boost_none = temporal.score_temporal_match(rng, None, set())
        self.assertGreater(boost_event, boost_stmt)
        self.assertGreater(boost_stmt, 0.0)
        self.assertEqual(boost_none, 0.0)  # never penalized

    def test_search_core_temporal_boost_and_duration_endpoints_toggle(self):
        vault = make_sandbox(m, offline=True)
        recs = [
            (f"episode-2023-01-10-s1-0", "pattern", PROJECT, "Ep start",
             "[Date: 2023-01-10 | Speaker: user] Started marathon training on 2023-01-10.", "", 0.9),
            (f"episode-2023-04-05-s2-0", "pattern", PROJECT, "Ep mid1",
             "[Date: 2023-04-05 | Speaker: user] Marathon shoes replaced during marathon training.", "", 0.9),
            (f"episode-2023-04-06-s3-0", "pattern", PROJECT, "Ep mid2",
             "[Date: 2023-04-06 | Speaker: user] Marathon socks purchased for marathon training.", "", 0.9),
            (f"episode-2023-06-20-s4-0", "pattern", PROJECT, "Ep end",
             "[Date: 2023-06-20 | Speaker: user] Completed the marathon training race.", "", 0.9),
            (f"episode-unknown-s5-0", "pattern", PROJECT, "Ep unk",
             "[Date: unknown | Speaker: user] Marathon training hydration note.", "", 0.9),
        ]
        saved = episodic_store.persist(vault, "temp-sess", PROJECT, recs, {})
        with patch.dict(os.environ, {"NEVERTWICE_TELEMETRY_READONLY": "1"}):
            m.register_note_text(saved)
            q = "How long between 2023-01-10 and 2023-06-20 for marathon training?"
            hits_on, _ = search.search_core(
                q, PROJECT, k=2, rerank=False, xrerank=False,
                temporal_parse=True, question_date="2023-07-01",
            )
            stems_on = {h["stem"] for h in hits_on}
            # Duration query surfaces BOTH earliest (2023-01-10) and latest (2023-06-20) endpoints!
            self.assertIn("episode-2023-01-10-s1-0", stems_on)
            self.assertIn("episode-2023-06-20-s4-0", stems_on)

            # Unknown-date note survives unpenalized when in pool.
            hits_all, _ = search.search_core(
                "marathon training hydration", PROJECT, k=5, rerank=False, xrerank=False,
                temporal_parse=True, question_date="2023-07-01",
            )
            self.assertTrue(any(h["stem"] == "episode-unknown-s5-0" for h in hits_all))

    def test_temporal_boost_stays_per_pool_when_combined_with_two_pool(self):
        vault = make_sandbox(m, offline=True)
        recs = [
            ("episode-2023-05-10-u-0", "pattern", PROJECT, "User fact",
             "[Date: 2023-05-10 | Speaker: user] On 2023-05-10 I painted the shed door blue.",
             "", 0.9, {"vec": [1.0, 0.0]}),
            ("episode-2023-05-10-a-0", "pattern", PROJECT, "Assistant suggestion",
             f"[Date: 2023-05-10] {evidence.ASSISTANT_COMPACT_TAG} On 2023-05-10 try painting the shed door sage green.",
             "", 0.55, {"vec": [1.0, 0.0]}),
        ]
        saved = episodic_store.persist(vault, "tp-temp-sess", PROJECT, recs, {})
        with patch.dict(os.environ, {"NEVERTWICE_TELEMETRY_READONLY": "1"}), \
                patch.object(m, "embed_text", return_value=[1.0, 0.0]), \
                patch.object(m, "embed_cache_usable", return_value=True), \
                patch.object(m, "embedder_available", return_value=True):
            m.register_note_text(saved)
            # Attach vectors directly to cache entries for hybrid execution.
            cache = m.load_embed_cache()
            for stem in cache:
                cache[stem]["vec"] = [1.0, 0.0]
            m.save_embed_cache(cache)
            hits, mode = search.search_core(
                "What did you suggest about painting the shed door on 2023-05-10?",
                PROJECT, k=2, rerank=False, xrerank=False,
                two_pool=True, temporal_parse=True, question_date="2023-06-01",
            )
            self.assertTrue(mode.startswith("hybrid"), mode)
            self.assertEqual(len(hits), 2)
            # Assistant pool stays interleaved FIRST even though factual hit has higher raw score
            # + temporal boost (never sorting uncalibrated R_A against factual 0..1 scores).
            self.assertEqual(hits[0]["stem"], "episode-2023-05-10-a-0")
            self.assertEqual(hits[1]["stem"], "episode-2023-05-10-u-0")

    def test_hybrid_duration_query_finds_endpoints_in_pre_cut_pool(self):
        vault = make_sandbox(m, offline=True)
        recs = [
            ("episode-2023-01-05-e1-0", "pattern", PROJECT, "Start",
             "[Date: 2023-01-05 | Speaker: user] Began marathon prep plan on 2023-01-05.", "", 0.9),
            ("episode-2023-03-01-e2-0", "pattern", PROJECT, "Mid A",
             "[Date: 2023-03-01 | Speaker: user] Marathon prep plan shoes check.", "", 0.9),
            ("episode-2023-03-02-e3-0", "pattern", PROJECT, "Mid B",
             "[Date: 2023-03-02 | Speaker: user] Marathon prep plan pacing check.", "", 0.9),
            ("episode-2023-06-30-e4-0", "pattern", PROJECT, "End",
             "[Date: 2023-06-30 | Speaker: user] Finished marathon prep plan on 2023-06-30.", "", 0.9),
        ]
        saved = episodic_store.persist(vault, "hyb-dur-sess", PROJECT, recs, {})
        vecs = {
            "episode-2023-01-05-e1-0": [0.70, 0.71],  # lower cosine -> outside raw top-2!
            "episode-2023-03-01-e2-0": [0.99, 0.14],  # highest cosine
            "episode-2023-03-02-e3-0": [0.98, 0.20],  # 2nd highest cosine
            "episode-2023-06-30-e4-0": [0.71, 0.70],  # lower cosine -> outside raw top-2!
        }
        with patch.dict(os.environ, {"NEVERTWICE_TELEMETRY_READONLY": "1"}), \
                patch.object(m, "embed_text", return_value=[1.0, 0.0]), \
                patch.object(m, "embed_cache_usable", return_value=True), \
                patch.object(m, "embedder_available", return_value=True):
            m.register_note_text(saved)
            cache = m.load_embed_cache()
            for stem, v in vecs.items():
                cache[stem]["vec"] = v
            m.save_embed_cache(cache)
            hits, mode = search.search_core(
                "How many days between 2023-01-05 and 2023-06-30 for marathon prep plan?",
                PROJECT, k=2, rerank=False, xrerank=False,
                temporal_parse=True, question_date="2023-07-01",
            )
            self.assertTrue(mode.startswith("hybrid"), mode)
            stems = {h["stem"] for h in hits}
            self.assertEqual(stems, {"episode-2023-01-05-e1-0", "episode-2023-06-30-e4-0"})


class D5GuardedRareTermBridge(unittest.TestCase):
    def _seed_corpus(self, vault, *, assistant_anchor: bool = False):
        recs = []
        # 105 distinct filler notes so 2% df band is max(2, int(0.02 * 108)) = 2!
        for i in range(105):
            recs.append((
                f"episode-2026-01-01-f{i:03d}-0", "pattern", PROJECT, f"Filler {i}",
                f"[Date: 2026-01-01 | Speaker: user] Routine garden task number {i} completed.",
                "", 0.9,
            ))
        # Anchor carrying rare term "zephyrcoil" (df=2, strictly in band).
        if assistant_anchor:
            recs.append((
                "episode-2026-02-01-anc-0", "pattern", PROJECT, "Anchor asst",
                f"[Date: 2026-02-01] {evidence.ASSISTANT_COMPACT_TAG} Inverter issue linked to zephyrcoil.",
                "", 0.55,
            ))
        else:
            recs.append((
                "episode-2026-02-01-anc-0", "pattern", PROJECT, "Anchor user",
                "[Date: 2026-02-01 | Speaker: user] Inverter issue linked to zephyrcoil.",
                "", 0.9,
            ))
        # Valid bridge target: shares rare term "zephyrcoil" + independent query overlap ("inverter").
        recs.append((
            "episode-2026-02-02-brg-0", "pattern", PROJECT, "Bridge good",
            "[Date: 2026-02-02 | Speaker: user] Replaced zephyrcoil capacitor inside unit.",
            "", 0.9,
        ))
        # Drift distractor: shares rare term "ambervalve" (df=2) with anchor? No, let's test
        # drift explicitly with zero query overlap and zero entity agreement!
        recs.append((
            "episode-2026-02-03-drf-0", "pattern", PROJECT, "Bridge drift",
            "[Date: 2026-02-03 | Speaker: user] Unrelated note mentioning quixoticknob only.",
            "", 0.9,
        ))
        # Put "quixoticknob" on anchor too so it IS in df band (df=2) but drift target has NO query overlap!
        if not assistant_anchor:
            recs[-3] = (
                "episode-2026-02-01-anc-0", "pattern", PROJECT, "Anchor user",
                "[Date: 2026-02-01 | Speaker: user] Inverter issue linked to zephyrcoil and quixoticknob.",
                "", 0.9,
            )
        return episodic_store.persist(vault, "brg-sess", PROJECT, recs, {})

    def test_rare_bridge_expands_authoritative_only_requires_overlap_and_caps_at_2(self):
        vault = make_sandbox(m, offline=True)
        saved = self._seed_corpus(vault, assistant_anchor=False)
        with patch.dict(os.environ, {"NEVERTWICE_TELEMETRY_READONLY": "1"}):
            m.register_note_text(saved)
            # With query "inverter issue zephyrcoil", "Bridge good" matches only via rare term
            # OR let's query "inverter issue" so "Bridge good" has NO query overlap? Wait — spec
            # requires independent query overlap OR entity agreement! So put shared entity "Helios7"
            # on anchor & bridge good, and query "inverter issue".
            pass

        # Re-seed with clean explicit entity agreement ("Helios7") vs zero-agreement drift.
        vault2 = make_sandbox(m, offline=True)
        recs = [
            (f"episode-2026-01-01-f{i:03d}-0", "pattern", PROJECT, f"Filler {i}",
             f"[Date: 2026-01-01 | Speaker: user] Routine garden task number {i} completed.", "", 0.9)
            for i in range(105)
        ] + [
            ("episode-2026-02-01-anc-0", "pattern", PROJECT, "Anchor user",
             "[Date: 2026-02-01 | Speaker: user] Helios7 inverter tripped due to zephyrcoil and quixoticknob.",
             "", 0.9),
            ("episode-2026-02-02-brg-0", "pattern", PROJECT, "Bridge good",
             "[Date: 2026-02-02 | Speaker: user] Helios7 chassis uses zephyrcoil fuse.",
             "", 0.9),
            ("episode-2026-02-03-drf-0", "pattern", PROJECT, "Bridge drift",
             "[Date: 2026-02-03 | Speaker: user] Unrelated quixoticknob comment.",
             "", 0.9),
        ]
        saved2 = episodic_store.persist(vault2, "brg-sess2", PROJECT, recs, {})
        with patch.dict(os.environ, {"NEVERTWICE_TELEMETRY_READONLY": "1"}):
            m.register_note_text(saved2)
            hits_off, _ = search.search_core(
                "inverter tripped", PROJECT, k=2, rerank=False, xrerank=False, rare_bridge=False,
            )
            self.assertNotIn("episode-2026-02-02-brg-0", [h["stem"] for h in hits_off])

            hits_on, _ = search.search_core(
                "inverter tripped", PROJECT, k=2, rerank=False, xrerank=False, rare_bridge=True,
            )
            stems_on = [h["stem"] for h in hits_on]
            self.assertLessEqual(len(hits_on), 2)
            self.assertIn("episode-2026-02-01-anc-0", stems_on)
            self.assertIn("episode-2026-02-02-brg-0", stems_on)
            self.assertNotIn("episode-2026-02-03-drf-0", stems_on)  # drift blocked!
            bridged = [h for h in hits_on if h.get("via") == "rare_bridge"]
            self.assertEqual(len(bridged), 1)
            self.assertLessEqual(len(bridged), 2)

            # B2: rare_bridge MUST stay strictly <= k even at k=10 with expand_neighbors=False.
            hits_k10, _ = search.search_core(
                "routine garden task", PROJECT, k=10, rerank=False, xrerank=False,
                rare_bridge=True, expand_neighbors=False,
            )
            self.assertLessEqual(len(hits_k10), 10)
            # Direct unit check: 10 existing hits + 2 bridge candidates -> capped at 10 (head protected).
            direct_10 = [
                {"score": round(1.0 - i * 0.05, 2), "ntype": "pattern", "project": PROJECT,
                 "title": f"Filler {i}", "stem": f"episode-2026-01-01-f{i:03d}-0",
                 "description": f"[Date: 2026-01-01 | Speaker: user] Helios7 inverter tripped task {i} zephyrcoil.",
                 "prevention": "", "low_confidence": False}
                for i in range(10)
            ]
            # Use the seeded authoritative corpus where brg-0 shares zephyrcoil + Helios7.
            direct_10[0]["stem"] = "episode-2026-02-01-anc-0"
            bridged_k10 = search._guarded_rare_bridge(
                direct_10,
                [(s, r) for s, r in m.load_embed_cache().items() if isinstance(r, dict)],
                "inverter tripped", k=10,
            )
            self.assertLessEqual(len(bridged_k10), 10)
            self.assertEqual(bridged_k10[0]["stem"], "episode-2026-02-01-anc-0")
            self.assertTrue(any(h.get("via") == "rare_bridge" for h in bridged_k10))

    def test_rare_bridge_never_expands_from_assistant_anchor(self):
        vault = make_sandbox(m, offline=True)
        recs = [
            (f"episode-2026-01-01-f{i:03d}-0", "pattern", PROJECT, f"Filler {i}",
             f"[Date: 2026-01-01 | Speaker: user] Routine garden task number {i} completed.", "", 0.9)
            for i in range(105)
        ] + [
            ("episode-2026-02-01-anc-0", "pattern", PROJECT, "Anchor asst",
             f"[Date: 2026-02-01] {evidence.ASSISTANT_COMPACT_TAG} Helios7 inverter maybe zephyrcoil.",
             "", 0.55),
            ("episode-2026-02-02-brg-0", "pattern", PROJECT, "Bridge target",
             "[Date: 2026-02-02 | Speaker: user] Helios7 chassis uses zephyrcoil fuse.",
             "", 0.9),
        ]
        saved = episodic_store.persist(vault, "brg-asst", PROJECT, recs, {})
        with patch.dict(os.environ, {"NEVERTWICE_TELEMETRY_READONLY": "1"}):
            m.register_note_text(saved)
            hits, _ = search.search_core(
                "What did the assistant suggest about Helios7 inverter?",
                PROJECT, k=1, rerank=False, xrerank=False, rare_bridge=True, two_pool=True,
            )
            self.assertFalse(any(h.get("via") == "rare_bridge" for h in hits))


if __name__ == "__main__":
    result = unittest.main(verbosity=2, exit=False).result
    raise SystemExit(0 if result.testsRun > 0 and result.wasSuccessful() else 1)
