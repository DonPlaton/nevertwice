"""P1: recover one exact source neighbor within existing result/quote budgets.

Real canonical persistence, indexes, search, API, CLI and MCP are exercised.
Only provider availability/embedding responses and route selection are controlled.
The synthetic answers have no query term; source identity is the oracle.
"""
from __future__ import annotations

import io
import json
import os
import sys
import unittest
from contextlib import ExitStack, redirect_stdout
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import _env_guard  # noqa: F401,E402
from _sandbox import make_sandbox  # noqa: E402
from nevertwice import api, episodic_store as store, index_sqlite, memory_hook as m  # noqa: E402
from nevertwice import memory_search as search, mcp_server  # noqa: E402

DAY = "2026-10-13"
PROJECT = "context_delivery"
QUERY = "Which permit did I buy for cedarworkshop539?"
RU_QUERY = "Какой пропуск я выбрал для cedarworkshop539?"
WITNESS = "Anchor witness hawthorn-782."


def quote_chars(rows):
    return sum(len(r.get("description", r.get("desc", ""))) + len(r.get("prevention", "")) for r in rows)


class DeliveryFixture(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)

    def install(self, route="lexical", query=QUERY, answer="Obsidian.", assistant=False, previous=False):
        self.vault = make_sandbox(m, offline=True)
        self.query = query
        self.head = f"episode-{DAY}-delivery-0"
        self.answer = f"episode-{DAY}-delivery-1"
        self.tail = f"episode-{DAY}-tail-0"
        self.head_desc = f"[Date: {DAY} | Speaker: user] {WITNESS} {query}"
        warning = (f"[Date: {DAY}] [Assistant context — NOT a confirmed user fact] " if assistant
                   else f"[Date: {DAY} | Speaker: user] ")
        self.answer_desc = warning + answer
        tail_desc = (f"[Date: {DAY} | Speaker: user] cedarworkshop539 "
                     + "The archive records unrelated packaging observations. " * 8)
        records = [(self.head, "pattern", PROJECT, "Workshop permit question", self.head_desc, "", 0.9),
                   (self.answer, "pattern", PROJECT, "Exact short reply", self.answer_desc, "", 0.55 if assistant else 0.9)]
        if previous:
            records.insert(0, (f"episode-{DAY}-delivery-9", "pattern", PROJECT, "Earlier reply",
                               f"[Date: {DAY} | Speaker: user] Copper.", "", 0.9))
        saved = store.persist(self.vault, "delivery-session", PROJECT, records, {})
        saved += store.persist(self.vault, "unrelated-tail", PROJECT,
                               [(self.tail, "pattern", PROJECT, "Archive record", tail_desc, "", 0.9)], {})
        m.register_note_text(saved)
        if route in ("semantic", "mixed"):
            cache = m.load_embed_cache()
            for stem, vector in ((self.head, [1.0, 0.0]), (self.tail, [0.8, 0.6]),
                                 (self.answer, [-1.0, 0.0])):
                if stem != self.answer or route == "semantic":
                    cache[stem]["vec"] = vector
            m.save_embed_cache(cache)
        self.sources = store.load(self.vault)
        self.raw_budget = quote_chars([self.sources[self.head], self.sources[self.tail]])
        self.stack.enter_context(patch.dict(os.environ, {"NEVERTWICE_TELEMETRY_READONLY": "1"}))
        self.stack.enter_context(patch.object(m, "generate_json", side_effect=AssertionError("recall called extraction")))
        embedded = route in ("semantic", "mixed")
        self.embed = self.stack.enter_context(patch.object(m, "embed_text", return_value=[1.0, 0.0] if embedded else None))
        self.stack.enter_context(patch.object(m, "embedder_available", return_value=embedded))
        self.stack.enter_context(patch.object(m, "embed_cache_usable", return_value=embedded))
        if route == "fts":
            index_sqlite.build()
            self.stack.enter_context(patch.object(m, "_scale_index", return_value=index_sqlite))
            self.stack.enter_context(patch.object(m, "scale_index_ready", return_value=True))
        else:
            self.stack.enter_context(patch.object(m, "_scale_index", return_value=None))

    def recall(self, k=2):
        return api.recall(self.query, PROJECT, k=k, rerank=False, xrerank=False)

    def assert_completion(self, rows, first):
        self.assertEqual(rows[0], first, "completion changed the first direct result or its genuine score")
        self.assertEqual([r["stem"] for r in rows], [self.head, self.answer])
        self.assertLessEqual(len(rows), 2)
        self.assertLessEqual(quote_chars(rows), self.raw_budget)
        child = rows[1]
        self.assertEqual(child["description"], self.answer_desc)
        self.assertEqual(child["score"], 0.0, "source linkage is not a semantic retrieval score")
        self.assertIs(child["low_confidence"], True)
        self.assertEqual(child.get("context_of"), self.head)
        self.assertIn(self.answer_desc, api.format_note(child))
        self.assertNotIn("complete", child)
        self.assertNotIn("current", child)


class ContextDeliveryAPI(DeliveryFixture):
    def test_english_short_answer_reaches_real_lexical_api_without_model_work(self):
        self.install()
        with patch.object(store, "context_neighbors", side_effect=AssertionError("k=1 inspected episodes")), \
                patch.object(store, "context_bundle", side_effect=AssertionError("k=1 inspected episodes"), create=True):
            first = self.recall(k=1)[0]
        before = {p.name: p.read_bytes() for p in (self.vault / "Episodes").glob("*.md")}
        self.assert_completion(self.recall(), first)
        self.assertEqual(self.embed.call_count, 0)
        self.assertEqual(before, {p.name: p.read_bytes() for p in (self.vault / "Episodes").glob("*.md")})

    def test_russian_short_answer_uses_source_adjacency_without_english_topic_rules(self):
        self.install(query=RU_QUERY, answer="Северный.")
        first = self.recall(k=1)[0]
        self.assert_completion(self.recall(), first)

    def test_semantic_route_preserves_direct_head_and_spends_one_query_embedding(self):
        self.install(route="semantic")
        first = self.recall(k=1)[0]
        calls = self.embed.call_count
        self.assert_completion(self.recall(), first)
        self.assertEqual(self.embed.call_count - calls, 1)

    def test_real_fts_lexical_route_delivers_the_same_exact_source(self):
        self.install(route="fts")
        with patch.object(index_sqlite, "search", wraps=index_sqlite.search) as searched:
            first = self.recall(k=1)[0]
            rows = self.recall()
        self.assertGreater(searched.call_count, 0, "the FTS route was not actually exercised")
        self.assert_completion(rows, first)

    def test_mixed_vector_and_text_route_delivers_an_unmatched_text_only_neighbor(self):
        self.install(route="mixed")
        first = self.recall(k=1)[0]
        self.assert_completion(self.recall(), first)

    def test_source_successor_is_preferred_without_adding_both_adjacent_passages(self):
        self.install(previous=True)
        first = self.recall(k=1)[0]
        rows = self.recall()
        self.assert_completion(rows, first)
        self.assertEqual(sum(bool(row.get("context_of")) for row in rows), 1)

    def test_negative_statement_remains_exact_and_does_not_become_a_confirmed_choice(self):
        self.install(answer="No, I have not chosen either.")
        first = self.recall(k=1)[0]
        self.assert_completion(self.recall(), first)

    def test_factual_question_cannot_import_assistant_suggestion_as_context(self):
        self.install(answer="Try the unconfirmed marigold-915 possibility.", assistant=True)
        rows = self.recall()
        self.assertTrue(rows)
        self.assertFalse(any("marigold-915" in r["description"] for r in rows))
        self.assertFalse(any(r.get("context_of") for r in rows))

    def test_real_fts_route_keeps_full_scoped_role_policy_for_assistant_neighbor(self):
        self.install(route="fts", answer="Try the unconfirmed marigold-915 possibility.", assistant=True)
        with patch.object(index_sqlite, "search", wraps=index_sqlite.search) as searched:
            rows = self.recall()
        self.assertGreater(searched.call_count, 0)
        self.assertTrue(rows)
        self.assertFalse(any("marigold-915" in r["description"] for r in rows))
        self.assertFalse(any(r.get("context_of") for r in rows))

    def test_long_neighbor_cannot_inflate_existing_quote_character_total(self):
        self.install(answer="Obsidian. " + "A detailed unrelated sentence. " * 30)
        first = self.recall(k=1)[0]
        rows = self.recall()
        self.assertEqual(rows[0], first)
        self.assertNotIn(self.answer, [r["stem"] for r in rows])
        self.assertLessEqual(quote_chars(rows), self.raw_budget)

    def test_changed_canonical_anchor_role_cannot_authorize_context_from_stale_cache(self):
        self.install()
        path = self.vault / self.sources[self.head]["episode_source"]
        raw = path.read_bytes()
        replacement = f"[Date: {DAY}] [Assistant context — NOT a confirmed user fact] {WITNESS} {self.query}"
        path.write_bytes(raw.replace(self.head_desc.encode(), replacement.encode()))
        self.assertFalse(any(r.get("context_of") for r in self.recall()))

    def test_code_only_search_does_no_source_context_io(self):
        self.vault = make_sandbox(m, offline=True)
        rows = []
        for title, desc in (("Serial transaction ordering", "Serial transaction writes require a single owner."),
                            ("Transaction recovery", "A serial transaction retry preserves the first successful write.")):
            stem = m.write_typed_note("Patterns", {"title": title, "description": desc}, PROJECT, DAY, [], "pattern")
            rows.append((stem, "pattern", PROJECT, title, desc, "", 0.9))
        m.register_note_text(rows)
        with patch.object(m, "_scale_index", return_value=None), \
                patch.object(store, "context_neighbors", side_effect=AssertionError("code-only search inspected episodes")), \
                patch.object(store, "context_bundle", side_effect=AssertionError("code-only search inspected episodes"), create=True):
            hits = api.recall("serial transaction", PROJECT, k=2, rerank=False, xrerank=False)
        self.assertEqual({r["stem"] for r in hits}, {r[0] for r in rows})
        self.assertFalse(any(r.get("context_of") for r in hits))

    def test_cli_json_delivers_the_selected_neighbor(self):
        self.install()
        output = io.StringIO()
        with patch.object(sys, "argv", ["memory_search.py", self.query, PROJECT, "--k=2", "--json"]), redirect_stdout(output):
            search.main()
        cli = json.loads(output.getvalue())
        self.assertIn(self.answer, [r["stem"] for r in cli])

    def test_mcp_text_delivers_the_selected_neighbor(self):
        self.install()
        text, error = mcp_server._tool_memory_search({"query": self.query, "project": PROJECT, "k": 2})
        self.assertFalse(error)
        self.assertIn(self.answer_desc, text)
        self.assertIn(self.answer, text)

    def test_bundle_returns_current_canonical_heads_with_the_existing_neighbor_contract(self):
        self.install()
        bundle = getattr(store, "context_bundle", None)
        self.assertTrue(callable(bundle), "one-inventory canonical head verification is missing")
        inventory = []
        real_scandir, real_listdir = os.scandir, os.listdir

        def counted_scandir(path):
            if Path(path) == self.vault / "Episodes":
                inventory.append("scandir")
            return real_scandir(path)

        def counted_listdir(path):
            if Path(path) == self.vault / "Episodes":
                inventory.append("listdir")
            return real_listdir(path)

        with patch("os.scandir", side_effect=counted_scandir), patch("os.listdir", side_effect=counted_listdir):
            heads, neighbors = bundle(self.vault, [self.head], project=PROJECT)
        self.assertLessEqual(len(inventory), 1, "canonical head verification repeated directory inventory")
        self.assertEqual(heads[self.head]["desc"], self.head_desc)
        self.assertEqual(heads[self.head]["project"], PROJECT)
        self.assertEqual([r["stem"] for r in neighbors[self.head]], [self.answer])
        self.assertEqual(neighbors, store.context_neighbors(self.vault, [self.head], project=PROJECT))


if __name__ == "__main__":
    result = unittest.main(verbosity=2, exit=False).result
    raise SystemExit(0 if result.testsRun > 0 and result.wasSuccessful() else 1)
