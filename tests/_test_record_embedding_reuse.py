"""Reuse only a proven valid vector for the same effective embedding input.

The real publisher, embedding dispatcher, cache, journal and SQLite execute.
Only the embedding HTTP boundary returns synthetic vectors; no model is used.
"""
from __future__ import annotations

import copy
import shutil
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
from nevertwice import embed_index, episodic_store, index_sqlite, memory_hook as m  # noqa: E402

REAL_EMBED = m.embed_text
REAL_USABLE = m.embed_cache_usable
STEM = "2026-10-30-reuse-pattern-workshop-route"
RECORD = (STEM, "pattern", "reuse", "Workshop route", "Source marker ambercrate741.",
          "Keep the receipt.", 0.9)


class RecordReuse(unittest.TestCase):
    def setUp(self):
        self.vault = make_sandbox(m, offline=True)
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        for name, value in (("EMBED_PROVIDER", "ollama"), ("EMBED_MODEL", "reuse-fixture-v1"),
                            ("EMBED_USE_PREFIX", False), ("EMBED_DOC_PREFIX", "document-old: ")):
            self.stack.enter_context(patch.object(m, name, value))
        self.stack.enter_context(patch.dict(m._EMBED_TEXT_MEMO, {"key": None, "vec": None}, clear=True))
        self.stack.enter_context(patch.object(m, "embed_cache_usable", REAL_USABLE))
        self.embedding = self.stack.enter_context(patch.object(m, "embed_text", wraps=REAL_EMBED))
        self.requests = []
        self.vector = [1.0, 0.0]
        self.respond = True

        def provider(url, payload, headers, timeout):
            self.requests.append({"url": url, "payload": copy.deepcopy(payload)})
            return {"embeddings": [copy.deepcopy(self.vector)]} if self.respond else None

        self.stack.enter_context(patch.object(m, "_embed_http", side_effect=provider))

    def cold_provider_memo(self):
        """Model a fresh process without discarding persisted publisher records."""
        self.requests.clear()
        self.embedding.reset_mock()
        m._EMBED_TEXT_MEMO.update(key=None, vec=None)

    @staticmethod
    def entry(record=RECORD, vector=None):
        stem, ntype, project, title, desc, prevention = record[:6]
        return {"ntype": ntype, "project": project, "title": title, "desc": desc,
                "prevention": prevention, "confidence": 0.9, "recurrence": 1,
                "vec": [1.0, 0.0] if vector is None else vector}

    def test_exact_replay_after_process_memo_reset_reuses_the_persisted_vector(self):
        m.update_embeddings([RECORD])
        self.assertEqual(len(self.requests), 1)
        self.cold_provider_memo()
        self.vector = [0.0, 1.0]
        m.update_embeddings([RECORD])
        self.assertEqual(len(self.requests), 0, "exact persisted replay still called the provider")
        self.assertEqual(m.load_embed_cache()[STEM]["vec"], [1.0, 0.0])

    def test_nonadjacent_duplicate_in_one_batch_embeds_once_per_unique_record(self):
        other = ("2026-10-30-reuse-pattern-other-route", "pattern", "reuse",
                 "Other workshop route", "Different source marker violetcrate652.", "", 0.9)
        m.update_embeddings([RECORD, other, RECORD])
        self.assertEqual(len(self.requests), 2, "the one-slot provider memo did not cover A-B-A")
        self.assertEqual(set(m.load_embed_cache()), {STEM, other[0]})

    def test_exact_batch_replay_does_not_repeat_embedding_work(self):
        records = [(f"2026-10-30-reuse-pattern-batch-{i}", "pattern", "reuse",
                    f"Workshop observation {i}", f"Verbatim sample marker route-{i}.", "", 0.9)
                   for i in range(4)]
        m.update_embeddings(records)
        self.assertEqual(len(self.requests), 4)
        before = copy.deepcopy(m.load_embed_cache())
        self.cold_provider_memo()
        m.update_embeddings(records)
        self.assertEqual(len(self.requests), 0)
        self.assertEqual(m.load_embed_cache(), before)

    def test_metadata_refresh_reuses_vector_and_publishes_current_fields(self):
        record = ("episode-2026-10-30-reuse-0", "pattern", "reuse", "Workshop source",
                  "[Date: 2026-10-30 | Speaker: user] A source observation remains unchanged.", "", 0.9)
        saved = episodic_store.persist(self.vault, "reuse-source", "reuse", [record], {})
        m.update_embeddings(saved)
        before = {p.name: p.read_bytes() for p in (self.vault / "Episodes").glob("*.md")}
        edited = (*saved[0][:6], 0.6, {**saved[0][7], "recurrence": 4, "resolved": True})
        self.cold_provider_memo()
        m.update_embeddings([edited])
        self.assertEqual(len(self.requests), 0, "non-input metadata forced another embedding")
        current = m.load_embed_cache()[record[0]]
        self.assertEqual(current["vec"], [1.0, 0.0])
        self.assertEqual((current["confidence"], current["recurrence"], current["resolved"]), (0.6, 4, True))
        self.assertEqual(current["episode_context"], saved[0][7]["episode_context"])
        sql = dict(index_sqlite.iter_candidates("reuse"))[record[0]]
        self.assertEqual((sql["confidence"], sql["recurrence"], sql["resolved"]), (0.6, 4, True))
        self.assertEqual(before, {p.name: p.read_bytes() for p in (self.vault / "Episodes").glob("*.md")})

    def test_each_changed_effective_text_field_requires_a_new_vector(self):
        cases = ((3, "Revised workshop route", "Revised workshop route\nSource marker ambercrate741.\nKeep the receipt."),
                 (4, "Reviewed source marker cobaltcrate814.", "Workshop route\nReviewed source marker cobaltcrate814.\nKeep the receipt."),
                 (5, "Check the signature.", "Workshop route\nSource marker ambercrate741.\nCheck the signature."))
        for field, value, expected_input in cases:
            with self.subTest(field=field):
                self.vector = [1.0, 0.0]
                m.update_embeddings([RECORD])
                self.cold_provider_memo()
                self.vector = [0.0, 1.0]
                changed = list(RECORD)
                changed[field] = value
                m.update_embeddings([tuple(changed)])
                self.assertEqual(len(self.requests), 1)
                self.assertEqual(self.requests[0]["payload"]["input"], expected_input)
                self.assertEqual(m.load_embed_cache()[STEM]["vec"], [0.0, 1.0])
                self.assertEqual(m.load_embed_cache()[STEM][("title", "desc", "prevention")[field - 3]], value)

    def test_project_change_does_not_reuse_another_projects_input_proof(self):
        m.update_embeddings([RECORD])
        self.cold_provider_memo()
        self.vector = [0.0, 1.0]
        changed = (*RECORD[:2], "other_reuse", *RECORD[3:])
        m.update_embeddings([changed])
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(self.embedding.call_args.kwargs["project"], "other_reuse")
        self.assertEqual(m.load_embed_cache()[STEM]["project"], "other_reuse")
        self.assertEqual(m.load_embed_cache()[STEM]["vec"], [0.0, 1.0])

    def test_foreign_space_metadata_demotes_old_vectors_and_forces_refresh(self):
        other = ("2026-10-30-reuse-pattern-unrelated", "pattern", "reuse", "Other observation", "Unrelated source.", "", 0.9)
        for foreign in ("ollama:other-model", "openai:reuse-fixture-v1"):
            with self.subTest(foreign=foreign):
                m.update_embeddings([RECORD, other])
                m.save_embed_meta({"model": foreign, "prefixed": False})
                self.assertFalse(REAL_USABLE())
                self.cold_provider_memo()
                self.vector = [0.0, 1.0]
                m.update_embeddings([RECORD])
                self.assertEqual(len(self.requests), 1)
                self.assertNotIn("vec", m.load_embed_cache()[other[0]])
                self.assertTrue(REAL_USABLE())
                self.assertEqual(m.load_embed_cache()[STEM]["vec"], [0.0, 1.0])

    def test_actual_document_prefix_change_requires_new_embedding(self):
        m.save_embed_meta({"model": m.embed_signature(), "prefixed": True})
        with patch.object(m, "EMBED_USE_PREFIX", True):
            m.update_embeddings([RECORD])
            self.assertTrue(self.requests[0]["payload"]["input"].startswith("document-old: "))
            self.cold_provider_memo()
            with patch.object(m, "EMBED_DOC_PREFIX", "document-new: "):
                m.update_embeddings([RECORD])
        self.assertEqual(len(self.requests), 1)
        self.assertTrue(self.requests[0]["payload"]["input"].startswith("document-new: "))

    def test_first_prefixed_write_stamps_the_actual_mode_used(self):
        with patch.object(m, "EMBED_USE_PREFIX", True):
            m.update_embeddings([RECORD])
        self.assertEqual(self.requests[0]["payload"]["input"],
                         "document-old: Workshop route\nSource marker ambercrate741.\nKeep the receipt.")
        self.assertTrue(m.load_embed_meta()["prefixed"],
                        "first-write metadata lost the document prefix actually sent")
        self.assertEqual(m.query_embed_kind(), "query")

    def test_same_process_prefix_change_cannot_reuse_the_dispatcher_old_memo(self):
        m.save_embed_meta({"model": m.embed_signature(), "prefixed": True})
        m.update_embeddings([RECORD])
        self.assertEqual(len(self.requests), 1)
        self.requests.clear()
        self.embedding.reset_mock()
        self.vector = [0.0, 1.0]
        # Deliberately keep _EMBED_TEXT_MEMO populated: changing the actual
        # provider input must invalidate it without a forced global memo reset.
        with patch.object(m, "EMBED_DOC_PREFIX", "document-new: "):
            m.update_embeddings([RECORD])
        self.assertEqual(len(self.requests), 1,
                         "dispatcher returned an old-prefix vector for a new input")
        self.assertTrue(self.requests[0]["payload"]["input"].startswith("document-new: "))
        self.assertEqual(m.load_embed_cache()[STEM]["vec"], [0.0, 1.0])

    def test_prefix_default_change_does_not_override_persisted_document_mode(self):
        m.save_embed_meta({"model": m.embed_signature(), "prefixed": True})
        with patch.object(m, "EMBED_USE_PREFIX", True):
            m.update_embeddings([RECORD])
        self.cold_provider_memo()
        self.assertFalse(m.EMBED_USE_PREFIX)
        self.assertEqual(m.doc_embed_kind(), "document")
        m.update_embeddings([RECORD])
        self.assertEqual(len(self.requests), 0, "an unused configuration default invalidated actual input")
        self.assertTrue(m.load_embed_meta()["prefixed"])

    def test_actual_prefix_mode_change_invalidates_previous_proof(self):
        m.save_embed_meta({"model": m.embed_signature(), "prefixed": True})
        with patch.object(m, "EMBED_USE_PREFIX", True):
            m.update_embeddings([RECORD])
        meta = m.load_embed_meta()
        meta["prefixed"] = False
        m.save_embed_meta(meta)
        self.cold_provider_memo()
        m.update_embeddings([RECORD])
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(self.requests[0]["payload"]["input"],
                         "Workshop route\nSource marker ambercrate741.\nKeep the receipt.")

    def test_unproven_legacy_vector_refreshes_once_then_can_be_reused(self):
        m.save_embed_cache({STEM: self.entry()})
        m.save_embed_meta({"model": m.embed_signature(), "prefixed": False})
        self.vector = [0.0, 1.0]
        m.update_embeddings([RECORD])
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(m.load_embed_cache()[STEM]["vec"], [0.0, 1.0])
        self.cold_provider_memo()
        m.update_embeddings([RECORD])
        self.assertEqual(len(self.requests), 0)

    def test_malformed_previous_vector_requires_repair_even_with_current_input_proof(self):
        for malformed in ([], [0.0, 0.0], [float("nan"), 0.0], [float("inf"), 0.0],
                          ["invalid", 0.0], [True, False], "not-a-vector"):
            with self.subTest(vector=malformed):
                m.update_embeddings([RECORD])
                current = copy.deepcopy(m.load_embed_cache())
                current[STEM]["vec"] = malformed
                m.save_embed_cache(current)
                self.cold_provider_memo()
                self.vector = [0.0, 1.0]
                m.update_embeddings([RECORD])
                self.assertEqual(len(self.requests), 1)
                self.assertEqual(m.load_embed_cache()[STEM]["vec"], [0.0, 1.0])

    def test_failed_changed_input_keeps_new_text_and_cannot_create_reusable_proof(self):
        m.update_embeddings([RECORD])
        self.cold_provider_memo()
        changed = (*RECORD[:4], "Reviewed source marker clearcrate953.", *RECORD[5:])
        self.respond = False
        m.update_embeddings([changed])
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(m.load_embed_cache()[STEM]["desc"], "Reviewed source marker clearcrate953.")
        self.assertNotIn("vec", m.load_embed_cache()[STEM])
        self.respond = True
        self.cold_provider_memo()
        m.update_embeddings([changed])
        self.assertEqual(len(self.requests), 1)
        self.cold_provider_memo()
        m.update_embeddings([changed])
        self.assertEqual(len(self.requests), 0)

    def test_invalid_new_provider_vector_never_becomes_reusable_evidence(self):
        for ordinal, malformed in enumerate(([0.0, 0.0], [float("nan"), 0.0], ["invalid", 0.0])):
            with self.subTest(vector=malformed):
                record = (f"2026-10-30-reuse-pattern-invalid-new-{ordinal}", *RECORD[1:])
                self.cold_provider_memo()
                self.vector = malformed
                m.update_embeddings([record])
                self.assertEqual(len(self.requests), 1)
                self.cold_provider_memo()
                self.vector = [0.0, 1.0]
                m.update_embeddings([record])
                self.assertEqual(len(self.requests), 1, "an invalid response acquired reusable proof")
                self.assertEqual(m.load_embed_cache()[record[0]]["vec"], [0.0, 1.0])
                self.cold_provider_memo()
                m.update_embeddings([record])
                self.assertEqual(len(self.requests), 0)

    def test_cold_source_rebuild_without_proof_refreshes_safely_once(self):
        record = ("episode-2026-10-30-rebuild-0", "pattern", "reuse", "Workshop source",
                  "[Date: 2026-10-30 | Speaker: user] A durable source observation.", "", 0.9)
        saved = episodic_store.persist(self.vault, "source-rebuild", "reuse", [record], {})
        m.update_embeddings(saved)
        paths = list((self.vault / "Episodes").glob("*.md"))
        before = {p.name: p.read_bytes() for p in paths}
        cold = self.vault / "cold"
        (cold / "Episodes").mkdir(parents=True)
        for source in paths:
            shutil.copyfile(source, cold / "Episodes" / source.name)
        m._rebase_vault(cold)
        self.cold_provider_memo()
        embed_index._run_embed(True)
        self.assertEqual(len(self.requests), 1)
        self.cold_provider_memo()
        m.update_embeddings(saved)
        self.assertEqual(len(self.requests), 1, "a rebuilt vector without publisher proof was trusted")
        self.cold_provider_memo()
        m.update_embeddings(saved)
        self.assertEqual(len(self.requests), 0)
        self.assertEqual(before, {p.name: p.read_bytes() for p in (cold / "Episodes").glob("*.md")})

    def test_text_only_opt_out_preserves_legacy_vector_and_space_metadata(self):
        m.save_embed_cache({STEM: self.entry()})
        meta = {"model": "ollama:reuse-fixture-v1", "prefixed": False}
        m.save_embed_meta(meta)
        m.register_note_text([RECORD])
        self.assertEqual(self.embedding.call_count, 0)
        self.assertEqual(self.requests, [])
        self.assertEqual(m.load_embed_cache()[STEM]["vec"], [1.0, 0.0])
        self.assertEqual(m.load_embed_meta(), meta)


if __name__ == "__main__":
    result = unittest.main(verbosity=2, exit=False).result
    raise SystemExit(0 if result.testsRun > 0 and result.wasSuccessful() else 1)
