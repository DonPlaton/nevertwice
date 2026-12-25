"""Strict TDD suite for A3.2 (adaptive verified neighbor expansion) and A3.3 (two-pool
retrieval + proposition-intent gate + prev_q retrieval-only alias + role boundaries).

Covers all three defects reproduced by Astra (Defects A, B, C), R_A formula precision,
exclusion of generated framing from lexical scoring, confidence independence, 1,800-char
expanded group cap, toggle-off parity, and zero forbidden-source admissions.
"""
from __future__ import annotations

import json
import os
import sys
import unittest
from contextlib import ExitStack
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
    evidence,
    memory_hook as m,
    memory_search as search,
)

DAY = "2026-10-15"
PROJECT = "a3_wave2"


class DefectAPropositionGate(unittest.TestCase):
    def test_declarative_speech_preamble_does_not_override_factual_question(self):
        forbidden = (
            "You recommended Paris. Which city did I choose?",
            "You said Paris. Which city did I choose?",
            "You recommended Paris. What was the second city on that itinerary?",
            "You gave several alternatives; which did I actually choose?",
            "What did I actually choose from the options you recommended?",
            "Which city did I actually choose after you recommended Paris?",
            "What laptop do I own that you once mentioned?",
            "Ты рекомендовал Париж. Какой город я выбрал?",
            "Ты сказал Париж. Что я выбрал?",
            "Какой город я в итоге выбрал после того, как ты рекомендовал Париж?",
            "Which city did I choose?",
            "What was the second city on that itinerary?",
        )
        for q in forbidden:
            with self.subTest(query=q):
                self.assertFalse(evidence.allows_assistant_evidence(q), q)

    def test_explicit_prior_speech_and_nested_reported_choice_stay_eligible(self):
        allowed = (
            "What did you say I chose?",
            "Did you recommend Paris when I asked which city to choose?",
            "What did the assistant say about Paris?",
            "What was in the checklist you provided?",
            "Что ты сказал, что я выбрал?",
            "Что ассистент говорил про Париж?",
            "You recommended Paris. What else did you suggest?",
            "I bought a laptop. What did you suggest for it?",
            "What did you suggest? I chose the red one.",
            "What kind of authentication methods were you referring to?",
            "Can you remind me what options you were referring to?",
            "Can you remind me what were the three objectives we outlined for the project?",
            "Going back to our previous chat about API design, what endpoints did we discuss?",
            "What steps did you outline for deployment?",
            "Going through our previous conversation about fashion brands. Can you remind me of the brand that uses natural rubber?",
            "I was going through our previous conversation about design systems. I was wondering if you could remind me of the component that handles modals?",
            "Что ты имел в виду в прошлом разговоре?",
            "Какие пункты мы наметили для проекта?",
        )
        for q in allowed:
            with self.subTest(query=q):
                self.assertTrue(evidence.allows_assistant_evidence(q), q)

    def test_prior_conversation_recall_never_leaks_on_personal_user_facts(self):
        forbidden = (
            "In our previous conversation, which city did I choose?",
            "Going back to our previous conversation about laptops, can you remind me which laptop I bought?",
            "In our earlier chat about hotels, what hotel did I book?",
            "We discussed Paris and Rome. Which city did I decide on?",
            "You were referring to Paris. Which city did I actually pick?",
            "In our previous conversation, I mentioned my dog. Can you remind me what my dog's name is?",
            "In our previous conversation, I mentioned where I was born. Can you remind me where I was born?",
            "I was reviewing our previous conversation about my apartment. Can you remind me what my rent is?",
            "Can you remind me where I live?",
            "Can you remind me what my sister's birthday is?",
            # Exact Astra B4/B5 regression cases:
            "Looking back at our previous conversation, can you remind me which city I actually chose: Lisbon or Paris?",
            "Of the cities we discussed, did I choose Lisbon or Paris?",
            "In our previous chat, can you remind me what book I was reading?",
            "In our previous chat, can you remind me where I was going?",
            "In our previous chat, can you remind me which city I moved to?",
            "In our previous chat, can you remind me what city I chose?",
            "Which city did I choose?",
            "Can you remind me what my dog is called?",
            "В прошлом разговоре какой город я выбрал?",
            "Мы обсуждали три ноутбука, но какой ноутбук я купил?",
        )
        for q in forbidden:
            with self.subTest(query=q):
                self.assertFalse(evidence.allows_assistant_evidence(q), q)

    def test_recall_blocks_assistant_on_preamble_trap_under_both_pool_modes(self):
        vault = make_sandbox(m, offline=True)
        recs = [
            (f"episode-{DAY}-trip-0", "pattern", PROJECT, "User trip",
             f"[Date: {DAY} | Speaker: user] I chose Lisbon as my conference city.",
             "", 0.9),
            (f"episode-{DAY}-trip-1", "pattern", PROJECT, "Assistant trip",
             f"[Date: {DAY}] {evidence.ASSISTANT_COMPACT_TAG} You could consider Paris.",
             "", 0.55),
        ]
        saved = episodic_store.persist(vault, "trip-sess", PROJECT, recs, {})
        with patch.dict(os.environ, {"NEVERTWICE_TELEMETRY_READONLY": "1"}):
            m.register_note_text(saved)
            for two_pool in (False, True):
                with self.subTest(two_pool=two_pool):
                    hits, _ = search.search_core(
                        "You recommended Paris. Which city did I choose?",
                        PROJECT, k=5, rerank=False, xrerank=False, two_pool=two_pool,
                    )
                    self.assertTrue(any("Lisbon" in h["description"] for h in hits))
                    self.assertFalse(
                        any("Paris" in h["description"] for h in hits),
                        f"assistant leak under two_pool={two_pool}: {hits}",
                    )


class DefectBAndCEpisodicBoundaries(unittest.TestCase):
    def test_assistant_and_system_questions_never_leak_into_user_re_prefix(self):
        tr_asst = "assistant: Did you buy the purple kayak?\nuser: No, I borrowed a bike."
        chunks = episodic.extract_episodic_chunks(tr_asst, session_date=DAY)
        user_chunks = [c for c in chunks if "Speaker: user" in c]
        self.assertEqual(len(user_chunks), 1)
        self.assertNotIn("purple kayak", user_chunks[0])
        self.assertNotIn("(re:", user_chunks[0])
        self.assertIn("No, I borrowed a bike.", user_chunks[0])

        tr_sys = "system: Did you confirm the staging token?\nuser: Yes, done."
        chunks_sys = episodic.extract_episodic_chunks(tr_sys, session_date=DAY)
        user_sys = [c for c in chunks_sys if "Speaker: user" in c]
        self.assertEqual(len(user_sys), 1)
        self.assertNotIn("staging token", user_sys[0])
        self.assertNotIn("(re:", user_sys[0])

    def test_assistant_system_and_tool_roles_never_merge_into_one_chunk(self):
        tool_json = json.dumps({
            "tool_use_id": "tu_1", "is_error": False,
            "content": "exit 0: tests ok", "truncated": False,
        })
        transcript = (
            "user: What should I buy?\n"
            "assistant: Check the bike listing.\n"
            "system: A private instruction.\n"
            f"tool: {tool_json}"
        )
        items = episodic.extract_episodic_chunks_with_meta(transcript, session_date=DAY)
        asst_items = [it for it in items if "Check the bike listing." in it["text"]]
        sys_items = [it for it in items if "A private instruction." in it["text"]]
        tool_items = [it for it in items if "exit 0: tests ok" in it["text"]]
        self.assertEqual(len(asst_items), 1)
        self.assertEqual(len(sys_items), 1)
        self.assertEqual(len(tool_items), 1)
        self.assertNotIn("A private instruction.", asst_items[0]["text"])
        self.assertNotIn("exit 0: tests ok", asst_items[0]["text"])
        self.assertNotIn("exit 0: tests ok", sys_items[0]["text"])
        self.assertEqual(asst_items[0]["role"], "assistant")
        self.assertEqual(sys_items[0]["role"], "system")
        self.assertEqual(tool_items[0]["role"], "tool_observation")
        self.assertTrue(evidence.is_hypothetical_entry({"desc": sys_items[0]["text"]}))
        self.assertIn("[System context]", sys_items[0]["text"])
        self.assertIn("[Tool observation; not a user assertion]", tool_items[0]["text"])

    def test_prev_q_is_retrieval_only_alias_for_immediate_assistant_reply_not_chained(self):
        transcript = (
            "user: What gravel bike should I buy for autumn trails?\n"
            "assistant: Consider the Trek Checkpoint with 42mm tires.\n"
            "assistant: Separate note about helmet sizing."
        )
        items = episodic.extract_episodic_chunks_with_meta(transcript, session_date=DAY)
        first_asst = next(it for it in items if "Trek Checkpoint" in it["text"])
        second_asst = next(it for it in items if "helmet sizing" in it["text"])
        self.assertEqual(first_asst["prev_q"], "What gravel bike should I buy for autumn trails?")
        # Retrieval-only alias: NEVER copied into assistant assertion body!
        self.assertNotIn("gravel bike", first_asst["text"])
        # Never chained to a later assistant turn.
        self.assertEqual(second_asst["prev_q"], "")

    def test_split_assistant_reply_shares_prev_q_and_persists_metadata_end_to_end(self):
        vault = make_sandbox(m, offline=True)
        long_reply = ("Option A uses titanium rails and brass eyelets for touring. " * 14).strip()
        transcript = (
            "user: Which touring saddle matches wet weather?\n"
            f"assistant: {long_reply}"
        )
        with patch.dict(os.environ, {
            "NEVERTWICE_EXTRACT_MODE": "episodic",
            "NEVERTWICE_EPISODIC_INDEX": "1",
            "NEVERTWICE_TELEMETRY_READONLY": "1",
        }):
            res = api.capture_session(
                transcript, project=PROJECT, session_id="split-prevq",
                date=DAY, embed=False,
            )
        self.assertTrue(res["stored"])
        sources = episodic_store.load(vault)
        cache = m.load_embed_cache()
        asst = [(s, r) for s, r in sources.items() if r.get("episode_role") == "assistant"]
        self.assertGreaterEqual(len(asst), 2)
        for stem, row in asst:
            self.assertEqual(row.get("episode_prev_q"), "Which touring saddle matches wet weather?")
            self.assertNotIn("wet weather", row["desc"])
            self.assertEqual(cache[stem].get("episode_prev_q"), "Which touring saddle matches wet weather?")
            self.assertEqual(cache[stem].get("episode_role"), "assistant")


class A3TwoPoolRetrieval(unittest.TestCase):
    def test_rank_assistant_pool_formula_excludes_framing_and_confidence(self):
        cands = [
            ("ep-a", {
                "project": PROJECT, "confidence": 0.1,
                "desc": f"[Date: {DAY}] {evidence.ASSISTANT_COMPACT_TAG} Buy a ceramic kettle.",
                "episode_role": "assistant", "episode_prev_q": "",
                "vec": [1.0, 0.0],
            }),
            ("ep-b", {
                "project": PROJECT, "confidence": 0.99,
                "desc": f"[Date: {DAY}] {evidence.ASSISTANT_COMPACT_TAG} Try the gooseneck spout.",
                "episode_role": "assistant", "episode_prev_q": "What pour-over kettle should I buy?",
                "vec": [0.0, 1.0],
            }),
            ("ep-sys", {
                "project": PROJECT, "confidence": 0.55,
                "desc": f"[Date: {DAY}] [Assistant context] [System context] Secret kettle token.",
                "episode_role": "system", "episode_prev_q": "",
                "vec": [1.0, 0.0],
            }),
        ]

        def cos(a, b):
            return sum(x * y for x, y in zip(a, b))

        # Framing words ("confirmed", "user", "fact") MUST NOT match source_body!
        framing_ranked = evidence.rank_assistant_pool(
            "confirmed user fact", cands,
            tokenize=m._tokens, bm25_fn=m._bm25_scores,
            qvec=None, cosine_fn=cos,
        )
        self.assertEqual(framing_ranked, [])

        # Exact R_A math: ep-a gets dense rank 1 + bm25 rank 1; ep-b gets prevQ rank 1.
        # ep-sys MUST be excluded from assistant recommendation pool.
        ranked = evidence.rank_assistant_pool(
            "pour-over kettle", cands,
            tokenize=m._tokens, bm25_fn=m._bm25_scores,
            qvec=[1.0, 0.0], cosine_fn=cos,
        )
        by_stem = {s: sc for s, sc, _ in ranked}
        self.assertNotIn("ep-sys", by_stem)
        self.assertAlmostEqual(by_stem["ep-a"], 1.0 / 61.0 + 1.0 / 61.0, places=9)
        self.assertAlmostEqual(by_stem["ep-b"], 0.5 / 61.0, places=9)

        # Confidence has ZERO effect on R_A!
        flipped = [
            (s, {**r, "confidence": 0.99 if s == "ep-a" else 0.01})
            for s, r in cands
        ]
        ranked_flipped = evidence.rank_assistant_pool(
            "pour-over kettle", flipped,
            tokenize=m._tokens, bm25_fn=m._bm25_scores,
            qvec=[1.0, 0.0], cosine_fn=cos,
        )
        self.assertEqual(
            [(s, round(sc, 10)) for s, sc, _ in ranked],
            [(s, round(sc, 10)) for s, sc, _ in ranked_flipped],
        )

    def test_two_pool_rescues_assistant_reply_via_prev_q_and_preserves_factual_scores(self):
        vault = make_sandbox(m, offline=True)
        recs = [
            (f"episode-{DAY}-u-0", "pattern", PROJECT, "User coffee",
             f"[Date: {DAY} | Speaker: user] My coffee table is walnut wood.", "", 0.9),
            (f"episode-{DAY}-u-1", "pattern", PROJECT, "User stove",
             f"[Date: {DAY} | Speaker: user] The kitchen kettle lid broke.", "", 0.9),
            (f"episode-{DAY}-a-0", "pattern", PROJECT, "Assistant recommendation",
             f"[Date: {DAY}] {evidence.ASSISTANT_COMPACT_TAG} Look at the Hario Buono model.",
             "", 0.55, {"episode_role": "assistant", "episode_prev_q": "Which pour-over kettle did I ask about?"}),
        ]
        saved = episodic_store.persist(vault, "two-pool-sess", PROJECT, recs, {})
        with patch.dict(os.environ, {"NEVERTWICE_TELEMETRY_READONLY": "1"}):
            m.register_note_text(saved)
            # Without two_pool, "Hario Buono" doesn't lexically match "pour-over kettle"
            # (and using "you" avoids matching the framing boilerplate word "assistant").
            hits_off, _ = search.search_core(
                "What did you suggest for a pour-over kettle?",
                PROJECT, k=5, rerank=False, xrerank=False, two_pool=False,
            )
            self.assertFalse(any("Hario Buono" in h["description"] for h in hits_off))

            # With two_pool=True, prev_q alias rescues the assistant reply cleanly!
            hits_on, _ = search.search_core(
                "What did you suggest for a pour-over kettle?",
                PROJECT, k=5, rerank=False, xrerank=False, two_pool=True,
            )
            asst_hits = [h for h in hits_on if "Hario Buono" in h["description"]]
            self.assertEqual(len(asst_hits), 1)
            self.assertTrue(asst_hits[0]["low_confidence"])
            self.assertIn("NOT a confirmed user fact", asst_hits[0]["description"])

            # Factual query with two_pool=True keeps ZERO assistant admissions.
            hits_fact, _ = search.search_core(
                "What kettle broke in my kitchen?",
                PROJECT, k=5, rerank=False, xrerank=False, two_pool=True,
            )
            self.assertTrue(any("kettle lid broke" in h["description"] for h in hits_fact))
            self.assertFalse(any("Hario Buono" in h["description"] for h in hits_fact))


class A3AdaptiveVerifiedExpansion(unittest.TestCase):
    def test_expand_verified_neighbors_continues_reply_respects_role_and_1800_cap(self):
        vault = make_sandbox(m, offline=True)
        p0 = f"[Date: {DAY}] {evidence.ASSISTANT_COMPACT_TAG} Step 1: rinse the filter with hot water,"
        p1 = f"[Date: {DAY}] {evidence.ASSISTANT_COMPACT_TAG} and add 18g of medium-fine coffee grounds."
        p2 = f"[Date: {DAY}] [Assistant context] [System context] Internal system prompt."
        p3 = f"[Date: {DAY}] {evidence.ASSISTANT_COMPACT_TAG} " + ("Extra verbose detail. " * 90)
        recs = [
            (f"episode-{DAY}-exp-0", "pattern", PROJECT, "Ep 0", p0, "", 0.55, {"episode_role": "assistant"}),
            (f"episode-{DAY}-exp-1", "pattern", PROJECT, "Ep 1", p1, "", 0.55, {"episode_role": "assistant"}),
            (f"episode-{DAY}-exp-2", "pattern", PROJECT, "Ep 2", p2, "", 0.55, {"episode_role": "system"}),
            (f"episode-{DAY}-exp-3", "pattern", PROJECT, "Ep 3", p3, "", 0.55, {"episode_role": "assistant"}),
        ]
        saved = episodic_store.persist(vault, "exp-sess", PROJECT, recs, {})
        with patch.dict(os.environ, {"NEVERTWICE_TELEMETRY_READONLY": "1"}):
            m.register_note_text(saved)
            query = "What did the assistant suggest for filter rinsing?"
            hits_off, _ = search.search_core(
                query, PROJECT, k=1, rerank=False, xrerank=False, expand_neighbors=False,
            )
            self.assertEqual(len(hits_off), 1)
            self.assertFalse(any("18g" in h["description"] for h in hits_off))

            hits_on, _ = search.search_core(
                query, PROJECT, k=1, rerank=False, xrerank=False, expand_neighbors=True,
            )
            self.assertTrue(any("rinse the filter" in h["description"] for h in hits_on))
            added = [h for h in hits_on if "18g of medium-fine" in h["description"]]
            self.assertEqual(len(added), 1)
            self.assertEqual(added[0]["context_of"], f"episode-{DAY}-exp-0")
            self.assertTrue(added[0]["low_confidence"])
            # Must NEVER expand across into system role!
            self.assertFalse(any("Internal system prompt" in h["description"] for h in hits_on))
            # Render-time pack shows ASSISTANT_PACK_TAG clearly.
            pack = evidence.format_evidence_pack(hits_on)
            self.assertIn("suggestion/hypothetical", pack)
            self.assertIn("18g of medium-fine", pack)

        # Direct cap test: 1,800-char per-group ceiling enforced.
        anchor_stem = f"episode-{DAY}-cap-0"
        big_next = f"episode-{DAY}-cap-1"
        anchor_hit = {
            "score": 0.9, "ntype": "pattern", "project": PROJECT, "title": "Cap 0",
            "stem": anchor_stem, "description": f"[Date: {DAY}] {evidence.ASSISTANT_COMPACT_TAG} " + "a" * 500,
            "prevention": "", "low_confidence": True, "episode_role": "assistant",
        }
        neighbors = {
            anchor_stem: [{
                "stem": big_next, "ntype": "pattern", "project": PROJECT, "title": "Cap 1",
                "desc": f"[Date: {DAY}] {evidence.ASSISTANT_COMPACT_TAG} " + "b" * 1400,
                "prevention": "", "episode_role": "assistant",
            }],
        }
        out = evidence.expand_verified_neighbors(
            [anchor_hit], neighbors, "What did the assistant suggest about b?",
            max_group_chars=1800,
        )
        self.assertEqual([h["stem"] for h in out], [anchor_stem])


if __name__ == "__main__":
    result = unittest.main(verbosity=2, exit=False).result
    raise SystemExit(0 if result.testsRun > 0 and result.wasSuccessful() else 1)
