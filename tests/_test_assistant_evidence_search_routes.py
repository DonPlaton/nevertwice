"""Assistant role policy also holds with real semantic fusion and SQLite FTS.

Canonical sources, cache publication, SQLite, score fusion and API recall remain
real. Synthetic vectors replace only the embedding provider, not the ranker.
"""
from __future__ import annotations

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
from nevertwice import api, episodic_store, index_sqlite, memory_hook as m  # noqa: E402
from nevertwice import memory_search as search  # noqa: E402

DAY = "2026-10-09"
OWN = "local_workshop"
FOREIGN = "other_workshop"
USER = (f"[Date: {DAY} | Speaker: user] I have not selected a heliumrail173 route; "
        "the workshop choice is still undecided.")
ASSISTANT = (
    f"[Date: {DAY}] [Assistant context — hypothetical/suggestion ONLY, NOT a confirmed "
    "user fact; use ONLY if asked about assistant suggestions/hypotheticals, "
    "otherwise treat as unprovided/unanswerable] "
    "An unconfirmed heliumrail173 possibility is the moonlantern528 route.")


class AssistantEvidenceSearchRoutes(unittest.TestCase):
    def setUp(self):
        self.vault = make_sandbox(m, offline=True)
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.dict(os.environ, {
            "NEVERTWICE_TELEMETRY_READONLY": "1",
        }))

    def seed(self, specs, *, embedded):
        records = []
        for ordinal, (project, role) in enumerate(specs):
            desc = ASSISTANT if role == "assistant" else USER
            record = (f"episode-{DAY}-{project}-{ordinal}", "pattern", project,
                      f"Workshop {role} evidence", desc, "", 0.55 if role == "assistant" else 0.9)
            records.extend(episodic_store.persist(
                self.vault, f"source-{project}", project, [record], m.load_embed_cache()))

        def document_vector(text, **kwargs):
            if not embedded:
                return None
            # The query vector is closest to the assistant evidence. Factual
            # eligibility must still select the user's conflicting evidence.
            return [1.0, 0.0] if "[Assistant context" in text else [0.0, 1.0]

        with patch.object(m, "embed_text", side_effect=document_vector), \
                patch.object(m, "embed_cache_usable", return_value=True):
            m.update_embeddings(records)

    def semantic_provider(self):
        stack = ExitStack()
        stack.enter_context(patch.object(m, "embedder_available", return_value=True))
        stack.enter_context(patch.object(m, "embed_cache_usable", return_value=True))
        stack.enter_context(patch.object(m, "embed_text", return_value=[1.0, 0.0]))
        return stack

    def assert_assistant_attributed(self, hits):
        carriers = [r for r in hits if "moonlantern528" in r["description"]]
        self.assertTrue(carriers, "wanted assistant evidence was unavailable")
        for row in carriers:
            self.assertEqual(row["description"], ASSISTANT)
            self.assertEqual(row["project"], OWN)
            self.assertNotIn("Speaker: user", row["description"])

    def test_semantic_query_preserves_english_and_russian_speech_recall(self):
        self.seed([(OWN, "user"), (OWN, "assistant")], embedded=True)
        for query in ("What did the assistant say about heliumrail173?",
                      "What did you mention about heliumrail173?",
                      "Что ты говорил про heliumrail173?",
                      "Что ассистент упоминал про heliumrail173?"):
            with self.subTest(query=query), self.semantic_provider():
                hits, mode = search.search_core(query, OWN, k=10, rerank=False, xrerank=False)
                self.assertTrue(mode.startswith("hybrid"), mode)
                self.assert_assistant_attributed(hits)

    def test_semantic_similarity_cannot_make_a_guessed_choice_a_user_fact(self):
        self.seed([(OWN, "user"), (OWN, "assistant")], embedded=True)
        for query in ("What route have I selected for heliumrail173?",
                      "Which option did I choose for heliumrail173?"):
            with self.subTest(query=query), self.semantic_provider():
                hits, mode = search.search_core(query, OWN, k=10, rerank=False, xrerank=False)
                self.assertTrue(mode.startswith("hybrid"), mode)
                self.assertTrue(any(r["description"] == USER for r in hits))
                self.assertFalse(any("moonlantern528" in r["description"] for r in hits),
                                 "the closest vector bypassed factual role eligibility")

    def test_semantic_assistant_fallback_ignores_confirmed_facts_in_another_project(self):
        self.seed([(OWN, "assistant"), (FOREIGN, "user")], embedded=True)
        # No query word occurs in the wanted source: a lexical-only replacement
        # cannot satisfy this test, even if it happens to report a hybrid mode.
        with self.semantic_provider():
            hits, mode = search.search_core("reservefootway583", OWN, k=10,
                                            rerank=False, xrerank=False)
        self.assertEqual(mode, "hybrid")
        self.assert_assistant_attributed(hits)
        self.assertTrue(all(r["project"] == OWN for r in hits))
        source = episodic_store.load(self.vault)
        assistant = next(r for r in source.values() if r["project"] == OWN)
        self.assertLess(assistant["confidence"], 0.9)

    def test_semantic_public_api_never_returns_another_projects_assistant(self):
        self.seed([(OWN, "user"), (OWN, "assistant"),
                   (FOREIGN, "user"), (FOREIGN, "assistant")], embedded=True)
        with self.semantic_provider():
            hits = api.recall("What did the assistant say about heliumrail173?", OWN,
                              k=10, rerank=False, xrerank=False)
            absent = api.recall("What did the assistant say about heliumrail173?",
                                "absent_workshop", k=10, rerank=False, xrerank=False)
        self.assert_assistant_attributed(hits)
        self.assertTrue(all(r["project"] == OWN for r in hits))
        self.assertEqual(absent, [])

    def test_real_fts_supports_attributed_english_and_russian_speech_queries(self):
        self.seed([(OWN, "user"), (OWN, "assistant")], embedded=False)
        self.assertTrue(index_sqlite.db_path().is_file())
        for query in ("What did you mention about heliumrail173?",
                      "Что ты говорил про heliumrail173?"):
            with self.subTest(query=query):
                # The real adapter's mode proves this fixture has functioning
                # SQLite FTS5, rather than silently testing its fallback parser.
                raw, raw_mode = index_sqlite.search(query, OWN, k=10)
                self.assertEqual(raw_mode, "lexical(fts)")
                self.assertTrue(any(r["description"] == ASSISTANT for r in raw))
                hits, mode = search.search_core(query, OWN, k=10,
                                                rerank=False, xrerank=False)
                self.assertEqual(mode, "lexical (no embedder)")
                self.assert_assistant_attributed(hits)
                self.assertTrue(all(r["low_confidence"] for r in hits))

    def test_fts_user_fact_results_exclude_an_unconfirmed_assistant_choice(self):
        self.seed([(OWN, "user"), (OWN, "assistant")], embedded=False)
        query = "What route have I selected for heliumrail173?"
        raw, raw_mode = index_sqlite.search(query, OWN, k=10)
        self.assertEqual(raw_mode, "lexical(fts)")
        self.assertTrue(any(r["description"] == ASSISTANT for r in raw),
                        "the raw FTS candidate fixture did not include the adversarial guess")
        hits = api.recall(query, OWN, k=10, rerank=False, xrerank=False)
        self.assertTrue(any(r["description"] == USER for r in hits))
        self.assertFalse(any("moonlantern528" in r["description"] for r in hits),
                         "raw FTS candidates bypassed factual role eligibility")

    def test_fts_assistant_fallback_ignores_confirmed_facts_in_another_project(self):
        self.seed([(OWN, "assistant"), (FOREIGN, "user")], embedded=False)
        query = "What route is recorded for heliumrail173?"
        raw, raw_mode = index_sqlite.search(query, OWN, k=10)
        self.assertEqual(raw_mode, "lexical(fts)")
        self.assertTrue(all(r["project"] == OWN for r in raw))
        hits = api.recall(query, OWN, k=10, rerank=False, xrerank=False)
        self.assert_assistant_attributed(hits)
        self.assertTrue(all(r["project"] == OWN for r in hits))

    def prepare_hook(self, specs, *, embedded, indexed):
        self.vault = make_sandbox(m, offline=True)
        self.seed(specs, embedded=embedded)
        if indexed:
            self.assertTrue(m.scale_index_ready(), "fixture did not build the real hook index")
        else:
            # Delete only this disposable derived index to exercise the cache
            # branch without replacing the candidate reader or ranker.
            index_sqlite.db_path().unlink()
            self.assertFalse(index_sqlite.index_exists())
        return m.load_embed_cache(), episodic_store.load(self.vault)

    @staticmethod
    def hook(query, cache, project=OWN):
        return m.retrieve_relevant(project, query, k=10, cache=cache,
                                   expand_hops=0, graph_expand=0, recency_fallback=False)

    def test_hook_fact_queries_exclude_assistant_guesses_before_injection(self):
        # More captured assistant text must not widen automatic factual injection.
        for indexed in (False, True):
            for embedded in (False, True):
                cache, sources = self.prepare_hook(
                    [(OWN, "user"), (OWN, "assistant")], embedded=embedded, indexed=indexed)
                for query in ("What route have I selected for heliumrail173?",
                              "Which option did I choose for heliumrail173?"):
                    with self.subTest(indexed=indexed, embedded=embedded, query=query), \
                            (self.semantic_provider() if embedded else ExitStack()):
                        hits = self.hook(query, cache)
                        self.assertTrue(any(sources[h["stem"]]["desc"] == USER for h in hits))
                        self.assertFalse(any(sources[h["stem"]]["desc"] == ASSISTANT for h in hits),
                                         "automatic injection admitted an assistant-only guess")

    def test_hook_explicit_speech_keeps_assistant_role_through_formatting(self):
        for indexed in (False, True):
            for embedded in (False, True):
                cache, sources = self.prepare_hook(
                    [(OWN, "user"), (OWN, "assistant")], embedded=embedded, indexed=indexed)
                for query in ("What did you mention about heliumrail173?",
                              "Что ты говорил про heliumrail173?"):
                    with self.subTest(indexed=indexed, embedded=embedded, query=query), \
                            (self.semantic_provider() if embedded else ExitStack()):
                        hits = self.hook(query, cache)
                        carriers = [h for h in hits if sources[h["stem"]]["desc"] == ASSISTANT]
                        self.assertTrue(carriers, "hook dropped requested assistant speech")
                        for hit in carriers:
                            line = m._fact_line(hit)
                            self.assertIn("[Assistant context", line)
                            self.assertIn("NOT a confirmed user fact", line)
                            self.assertNotIn("Speaker: user", line)
                            self.assertEqual(hit["episode_project"], OWN)

    def test_hook_assistant_fallback_is_scoped_to_its_own_project(self):
        for indexed in (False, True):
            for embedded in (False, True):
                cache, sources = self.prepare_hook(
                    [(OWN, "assistant"), (FOREIGN, "user")], embedded=embedded, indexed=indexed)
                with self.subTest(indexed=indexed, embedded=embedded), \
                        (self.semantic_provider() if embedded else ExitStack()):
                    hits = self.hook("What route is recorded for heliumrail173?", cache)
                    self.assertTrue(hits, "foreign confirmation suppressed an assistant-only project")
                    for hit in hits:
                        self.assertEqual(hit["episode_project"], OWN)
                        self.assertEqual(sources[hit["stem"]]["desc"], ASSISTANT)
                        self.assertLess(sources[hit["stem"]]["confidence"], 0.9)

    def test_hook_foreign_assistant_cannot_enter_local_fact_injection(self):
        for indexed in (False, True):
            for embedded in (False, True):
                cache, sources = self.prepare_hook(
                    [(OWN, "user"), (FOREIGN, "assistant")], embedded=embedded, indexed=indexed)
                with self.subTest(indexed=indexed, embedded=embedded), \
                        (self.semantic_provider() if embedded else ExitStack()):
                    hits = self.hook("What route is recorded for heliumrail173?", cache)
                    self.assertTrue(hits)
                    for hit in hits:
                        self.assertEqual(hit["episode_project"], OWN)
                        self.assertEqual(sources[hit["stem"]]["desc"], USER)
                    self.assertEqual(self.hook("heliumrail173", cache, "absent_workshop"), [])


if __name__ == "__main__":
    result = unittest.main(verbosity=2, exit=False).result
    raise SystemExit(0 if result.testsRun > 0 and result.wasSuccessful() else 1)
