"""Query-aware hooks retain semantic evidence at the lexical prefilter boundary."""
from __future__ import annotations

import io
from inspect import signature
import json
import math
from contextlib import ExitStack, closing, redirect_stdout
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = next(parent for parent in HERE.parents if (parent / "tests" / "_env_guard.py").is_file())
sys.path[:0] = [str(ROOT / "tests"), str(ROOT)]
import _env_guard  # noqa: F401,E402  isolate before product imports
from _sandbox import make_sandbox  # noqa: E402
from nevertwice import index_sqlite, memory_hook as m  # noqa: E402

PROJECT = "journalworkshop"
FOREIGN = "paintworkshop"
DAY = "2026-11-16"
MODEL = "a181-synthetic"
QUERY = "Where is the duplicate suppression safeguard recorded?"
UNRELATED = "How should I refrigerate leftover custard safely?"
ANSWER = "Persist the idempotency stamp before journal replay."
LEXICAL_DECOY = "The duplicate button copies paint layers into a new palette."
FOREIGN_CANARY = "Suppression stamps for the paint queue belong in the silver folio."
BUDGET = 420
K = 3
QUERY_VECTOR = [1.0, 0.0, 0.0, 0.0]
UNRELATED_VECTOR = [0.0, 0.0, 0.0, 1.0]
ORTHOGONAL = [0.0, 0.0, 1.0, 0.0]
REAL_EMBED = m.embed_text
REAL_CACHE_USABLE = m.embed_cache_usable


def unit_with_cosine(cosine: float) -> list[float]:
    return [cosine, math.sqrt(1.0 - cosine**2), 0.0, 0.0]


class RetrievalCandidateCoverage(unittest.TestCase):
    def setUp(self):
        self.vault = make_sandbox(m, prefix="a181_scope_", offline=True)
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.projects_root = self.vault / "project-roots"
        for project in (PROJECT, FOREIGN):
            (self.projects_root / project).mkdir(parents=True)
        self.stack.enter_context(patch.multiple(
            m, PROJECT_ROOTS=[str(self.projects_root)], _ROOTS_NORM=[m._norm_path(str(self.projects_root))],
            PROMPT_RECALL_ENABLED=True, PROMPT_RECALL_K=K, PROMPT_RECALL_MIN_CHARS=16,
            PROMPT_RECALL_MAX_PER_SESSION=6, PROMPT_RECALL_MIN_VALUE=0.0,
            INJECT_CONTEXT=True, INJECT_BUDGET_CHARS=BUDGET, INJECT_CROSS_PROJECT=False,
            GRAPH_HOPS=0, RETRIEVAL_PREFILTER_LIMIT=600, RETRIEVAL_SIM_FLOOR=0.40,
            RETRIEVAL_CONFIDENT_MARGIN=0.15, RETRIEVAL_FUSION="calibrated", RANKER="hybrid",
            EMBED_PROVIDER="ollama", EMBED_MODEL=MODEL, embed_cache_usable=REAL_CACHE_USABLE,
            _EMBED_TEXT_MEMO={"key": None, "vec": None},
        ))
        # Test directories are transient by design. Project derivation remains real.
        self.stack.enter_context(patch.object(m, "is_tracked_project", side_effect=self.tracked))
        self.available = self.stack.enter_context(patch.object(m, "embedder_available", return_value=True))
        self.embed = self.stack.enter_context(patch.object(m, "embed_text", wraps=REAL_EMBED))
        self.http = self.stack.enter_context(patch.object(m, "_embed_http", side_effect=self.synthetic_embed))
        self.records = {}
        self.noise = 0
        self.patterns = self.vault / "Patterns"
        self.patterns.mkdir(exist_ok=True)
        self.answer_stem = self.note(PROJECT, "Idempotency stamp", ANSWER, unit_with_cosine(0.90))
        self.decoy_stem = self.note(PROJECT, "Duplicate keyboard shortcut", LEXICAL_DECOY, None)
        self.canary_stem = self.note(FOREIGN, "Paint queue folio", FOREIGN_CANARY, QUERY_VECTOR)
        self.assertFalse(m._tokens(QUERY) & m._tokens(f"{self.answer_stem} {ANSWER}"))

    def tracked(self, cwd: str) -> bool:
        return Path(cwd).parent == self.projects_root and Path(cwd).is_dir()

    def synthetic_embed(self, _url, payload, _headers, _timeout):
        self.assertEqual(payload["model"], MODEL)
        vectors = {QUERY: QUERY_VECTOR, UNRELATED: UNRELATED_VECTOR}
        self.assertIn(payload["input"], vectors, "unexpected text sent to the query embedder")
        return {"embeddings": [vectors[payload["input"]]]}

    def note(self, project, title, desc, vec):
        stem = m.typed_stem(DAY, project, "pattern", title)
        self.assertNotIn(stem, self.records)
        row = {"project": project, "ntype": "pattern", "title": title, "desc": desc,
               "prevention": "", "recurrence": 1, "vec": vec}
        self.records[stem] = row
        fm = m.fm_block({"type": "pattern", "project": project, "date": DAY, "title": title,
                         "recurrence": 1})
        (self.patterns / f"{stem}.md").write_text(
            f"{fm}\n\n# {title}\n\n{desc}\n\n**Project:** [[{project}]]\n**Date:** {DAY}\n",
            encoding="utf-8",
        )
        return stem

    def publish(self, same_project_count):
        current_count = sum(row["project"] == PROJECT for row in self.records.values())
        for _ in range(same_project_count - current_count):
            self.noise += 1
            self.note(PROJECT, f"Archive inventory {self.noise}",
                      "Keep a list of the inactive bazaar items.", ORTHOGONAL)
        self.assertTrue(m.acquire_lock(timeout_s=5), "fixture failed to take its isolated vault lock")
        try:
            self.assertTrue(m.save_embed_cache(dict(self.records)))
            self.assertTrue(m.save_embed_meta({"model": m.embed_signature(), "prefixed": False}))
            self.assertEqual(index_sqlite.build(), same_project_count + 1)
        finally:
            m.release_lock()
        self.assertTrue(m.scale_index_ready())
        self.assertTrue(m.embed_cache_usable())
        self.assertEqual(index_sqlite.candidate_count(PROJECT), same_project_count)
        self.assertEqual(index_sqlite.candidate_count(FOREIGN), 1)
        with closing(index_sqlite._connect()) as con:
            self.assertTrue(index_sqlite._has_fts(con), "fixture requires SQLite FTS5")
            matches = {stem for (stem,) in con.execute(
                "SELECT notes.stem FROM notes_fts JOIN notes ON notes.stem=notes_fts.stem "
                "WHERE notes.project=? AND notes_fts MATCH ?", (PROJECT, "duplicate"))}
        self.assertEqual(matches, {self.decoy_stem})

    def emit(self, session, *, project=PROJECT, query=QUERY, embedded=True):
        cwd = str(self.projects_root / project)
        self.assertEqual(m.derive_project_from_cwd(cwd), project)
        self.available.return_value = embedded
        self.embed.reset_mock()
        self.http.reset_mock()
        m._EMBED_TEXT_MEMO.update(key=None, vec=None)
        stdout = io.StringIO()
        with redirect_stdout(stdout):
            m.emit_prompt_recall(cwd, query, session)
        self.assertEqual(self.embed.call_count, int(embedded), "duplicate or absent query embedding")
        self.assertEqual(self.http.call_count, int(embedded), "unexpected embedding backend calls")
        if embedded:
            call = self.embed.call_args
            args = signature(REAL_EMBED).bind(*call.args, **call.kwargs).arguments
            self.assertEqual(args["text"], query)
            self.assertEqual(args["project"], project)
        raw = stdout.getvalue()
        if not raw:
            return ""
        hook = json.loads(raw)["hookSpecificOutput"]
        self.assertEqual(hook["hookEventName"], "UserPromptSubmit")
        context = hook["additionalContext"]
        self.assertLessEqual(len(context), BUDGET)
        return context

    def test_semantic_only_fact_survives_prefilter_boundary(self):
        for count in (599, 600, 601):
            with self.subTest(same_project_count=count):
                self.publish(count)
                context = self.emit(f"threshold-{count}")
                self.assertIn(ANSWER, context, f"semantic fact disappeared at {count} scoped notes")
                self.assertNotIn(FOREIGN_CANARY, context)

    def test_clear_fact_survives_shortlist_background_bias(self):
        for i in range(24):
            title = f"Transaction checkpoint {i}"
            desc = "A checkpoint preserves the checksum of the ledger snapshot."
            self.assertFalse(m._tokens(QUERY) & m._tokens(f"{title} {desc}"))
            self.note(PROJECT, title, desc, unit_with_cosine(0.86))
        self.publish(601)
        context = self.emit("confidence")
        self.assertIn(ANSWER, context, "a clear fact relative to the full scope was lost")

    def test_missing_embedder_retains_lexical_context(self):
        self.publish(601)
        context = self.emit("offline", embedded=False)
        self.assertIn(LEXICAL_DECOY, context)
        self.assertNotIn(ANSWER, context)
        self.assertNotIn(FOREIGN_CANARY, context)

    def test_unrelated_query_abstains(self):
        self.publish(601)
        self.assertEqual(self.emit("unrelated", query=UNRELATED), "")
        self.assertEqual(m._load_prompt_recall_state("unrelated")["count"], 0)

    def test_foreign_fact_is_recallable_in_its_own_project_only(self):
        self.publish(601)
        self.assertIn(FOREIGN_CANARY, self.emit("foreign-own", project=FOREIGN))
        self.assertNotIn(FOREIGN_CANARY, self.emit("foreign-excluded"))


if __name__ == "__main__":
    result = unittest.main(verbosity=2, exit=False).result
    raise SystemExit(0 if result.testsRun > 0 and result.wasSuccessful() else 1)
