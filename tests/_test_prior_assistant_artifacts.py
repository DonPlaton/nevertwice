"""Prior assistant artifacts are retrievable without confirming user choices."""
from __future__ import annotations

from contextlib import ExitStack
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import _env_guard  # noqa: F401,E402
import _test_assistant_evidence_search_routes as routes  # noqa: E402
from nevertwice import evidence  # noqa: E402


POSITIVE = (
    "Which item was in the checklist you provided?",
    "What did you provide in the checklist?",
    "What have you given me before?",
    "Which item was in the checklist you gave me earlier?",
    "What did you list about my choice?",
    "Which items had you previously listed?",
    "Что ты мне ранее дал?",
    "Что вы перечислили в перечне?",
    "Какой пункт был в списке, который ты привёл?",
    "Что ты предоставила мне раньше?",
    "Что вы ранее составили для меня?",
)
NEGATIVE = (
    "Can you provide a checklist?",
    "Will you give me a checklist?",
    "Could you list the materials?",
    "Составь список материалов",
    "Можешь перечислить материалы?",
    "What was in the checklist I gave Maria?",
    "What did Maria provide?",
    "Что перечислил коллега?",
    "You gave several alternatives; which did I actually choose?",
    "You listed alternatives; which option have I adopted?",
    "Ты дал несколько вариантов; что я в итоге выбрал?",
)
QUERIES = (
    "What was in the heliumrail173 checklist you provided?",
    "Что ты перечислил про heliumrail173?",
)


class PriorAssistantArtifacts(unittest.TestCase):
    def setUp(self):
        self.fixture = routes.AssistantEvidenceSearchRoutes()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def test_past_artifact_attribution_in_both_languages(self):
        for query in POSITIVE:
            with self.subTest(query=query):
                self.assertTrue(evidence.allows_assistant_evidence(query))

    def test_new_requests_other_authors_and_actual_choices_stay_factual(self):
        for query in NEGATIVE:
            with self.subTest(query=query):
                self.assertFalse(evidence.allows_assistant_evidence(query))

    def test_real_fts_and_api_deliver_attributed_artifact(self):
        self.fixture.seed([(routes.OWN, "user"), (routes.OWN, "assistant"),
                           (routes.FOREIGN, "assistant")], embedded=False)
        before = {p.name: p.read_bytes() for p in (self.fixture.vault / "Episodes").glob("*.md")}
        for query in QUERIES:
            with self.subTest(query=query):
                raw, mode = routes.index_sqlite.search(query, routes.OWN, k=10)
                self.assertEqual(mode, "lexical(fts)")
                self.assertTrue(any(hit["description"] == routes.ASSISTANT for hit in raw))
                hits = routes.api.recall(query, routes.OWN, k=10, rerank=False, xrerank=False)
                self.fixture.assert_assistant_attributed(hits)
                self.assertLessEqual(len(hits), 10)
                self.assertTrue(all(hit["project"] == routes.OWN for hit in hits))
                self.assertTrue(all(hit["low_confidence"] for hit in hits))
        self.assertEqual(before, {p.name: p.read_bytes() for p in (self.fixture.vault / "Episodes").glob("*.md")})

    def test_real_semantic_fusion_delivers_attributed_artifact(self):
        self.fixture.seed([(routes.OWN, "user"), (routes.OWN, "assistant")], embedded=True)
        for query in QUERIES:
            with self.subTest(query=query), self.fixture.semantic_provider():
                hits, mode = routes.search.search_core(query, routes.OWN, k=10, rerank=False, xrerank=False)
                self.assertTrue(mode.startswith("hybrid"), mode)
                self.fixture.assert_assistant_attributed(hits)

    def test_hook_index_and_cache_routes_preserve_role_and_source(self):
        for indexed in (False, True):
            for embedded in (False, True):
                cache, sources = self.fixture.prepare_hook(
                    [(routes.OWN, "user"), (routes.OWN, "assistant"), (routes.FOREIGN, "assistant")],
                    embedded=embedded, indexed=indexed)
                for query in QUERIES:
                    with self.subTest(indexed=indexed, embedded=embedded, query=query), (
                            self.fixture.semantic_provider() if embedded else ExitStack()):
                        hits = self.fixture.hook(query, cache)
                        carriers = [hit for hit in hits if sources[hit["stem"]]["desc"] == routes.ASSISTANT]
                        self.assertTrue(carriers)
                        self.assertTrue(all(sources[hit["stem"]]["confidence"] == 0.55 for hit in carriers))
                        self.assertTrue(all(sources[hit["stem"]]["project"] == routes.OWN for hit in hits))
                        for hit in carriers:
                            self.assertEqual(hit["episode_project"], routes.OWN)
                            rendered = routes.m._fact_line(hit)
                            self.assertIn("[Assistant context", rendered)
                            self.assertIn("NOT a confirmed user fact", rendered)
                            self.assertNotIn("Speaker: user", rendered)
                        self.assertLessEqual(len(hits), 10)

    def test_background_artifact_does_not_leak_into_factual_recall(self):
        self.fixture.seed([(routes.OWN, "user"), (routes.OWN, "assistant")], embedded=True)
        query = "You gave heliumrail173 alternatives; which did I actually choose?"
        with self.fixture.semantic_provider():
            hits = routes.api.recall(query, routes.OWN, k=10, rerank=False, xrerank=False)
        self.assertTrue(any(hit["description"] == routes.USER for hit in hits))
        self.assertFalse(any(hit["description"] == routes.ASSISTANT for hit in hits))


if __name__ == "__main__":
    result = unittest.main(verbosity=2, exit=False).result
    raise SystemExit(0 if result.testsRun > 0 and result.wasSuccessful() else 1)
