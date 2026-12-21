"""Bound the live decoded vectors using real SQLite and automatic recall."""
from contextlib import ExitStack, closing, redirect_stdout
from datetime import date
from hashlib import sha256
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
import weakref

ROOT = next(parent for parent in Path(__file__).resolve().parents
            if (parent / "tests" / "_env_guard.py").is_file())
sys.path[:0] = [str(ROOT / "tests"), str(ROOT)]
import _env_guard  # noqa: F401,E402 - isolate before loading the engine
from _sandbox import make_sandbox  # noqa: E402
from nevertwice import index_sqlite as index, memory_hook as m  # noqa: E402


PROJECT = "packedworkshop"
FOREIGN = "otherworkshop"
QUERY = "Where is the quartz fencing instruction?"
QUERY_VECTOR = [1.0, 0.0, 0.0, 0.0]
LEXICAL = "Quartz fencing credentials live in cabinet 42."
PRIMARY = "The initial recovery logs reside in the amber folio."
FOREIGN_CANARY = "Quartz fencing belongs in the foreign ultraviolet ledger."
DEGRADED = "recall ran on word matching only: the embedder did not answer in time"
DAY = date.today().isoformat()
K, BUDGET, N = 3, 550, 64
REAL_CACHE_USABLE = m.embed_cache_usable


class ObservedVector(list):
    """Unchanged list operations, with weak-reference support."""


class LifetimeProbe:
    def __init__(self, decode):
        self.decode = decode
        self.decoded = self.highwater = 0
        self.live = {}

    def unpack(self, blob):
        vector = ObservedVector(self.decode(blob))
        key = id(vector)
        self.live[key] = weakref.ref(vector, lambda _: self.live.pop(key, None))
        self.decoded += 1
        self.highwater = max(self.highwater, len(self.live))
        return vector


class PackedRecall(unittest.TestCase):
    def setUp(self):
        self.vault = make_sandbox(m, "a181_packed_", offline=True)
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.multiple(index, _BINARY=False, VEC_FORMAT="e", _VEC_SIZE=2))
        self.roots = self.vault / "fixture-projects"
        self.cwd = self.roots / PROJECT
        self.cwd.mkdir(parents=True)
        stack.enter_context(patch.multiple(
            m, PROJECT_ROOTS=[str(self.roots)], _ROOTS_NORM=[m._norm_path(str(self.roots))],
            PROMPT_RECALL_ENABLED=True, PROMPT_RECALL_MODE="smart", PROMPT_RECALL_K=K,
            PROMPT_RECALL_MIN_CHARS=16, PROMPT_RECALL_MAX_PER_SESSION=6,
            PROMPT_RECALL_MIN_VALUE=0.0, INJECT_CONTEXT=True, INJECT_BUDGET_CHARS=BUDGET,
            INJECT_CROSS_PROJECT=False, GRAPH_HOPS=0, RETRIEVAL_PREFILTER_LIMIT=600,
            RETRIEVAL_SIM_FLOOR=0.40, RETRIEVAL_CONFIDENT_MARGIN=0.15,
            RETRIEVAL_FUSION="calibrated", FUSION_SEM_WEIGHT=1.0,
            RANKER="hybrid", RETRIEVAL_DIVERGENCE=0.0, RETRIEVAL_DECAY_HALFLIFE=0,
            embed_cache_usable=REAL_CACHE_USABLE,
        ))
        stack.enter_context(patch.object(m, "is_tracked_project", side_effect=self.tracked))
        self.available = stack.enter_context(patch.object(m, "embedder_available", return_value=True))
        self.model = stack.enter_context(patch.object(m, "embed_text", side_effect=self.embedding))
        self.writer = stack.enter_context(patch.object(m, "generate_json",
                                                       side_effect=AssertionError("unexpected inference")))
        self.rows = {}

    def tracked(self, cwd):
        return Path(cwd) == self.cwd and self.cwd.is_dir()

    def embedding(self, text, *, kind, timeout, project):
        self.assertEqual(text, QUERY)
        self.assertEqual(project, PROJECT)
        self.assertTrue(self.available.return_value, "embedding attempted in offline mode")
        return list(QUERY_VECTOR)

    def note(self, title, body, vec, *, project=PROJECT):
        stem = m.typed_stem(DAY, project, "pattern", title)
        self.assertNotIn(stem, self.rows)
        self.rows[stem] = {"project": project, "ntype": "pattern", "title": title, "desc": body,
                           "prevention": "", "recurrence": 1, "vec": vec}
        folder = self.vault / "Patterns"
        folder.mkdir(exist_ok=True)
        fm = m.fm_block({"type": "pattern", "project": project, "date": DAY, "title": title})
        (folder / f"{stem}.md").write_bytes(
            f"{fm}\n\n# {title}\n\n{body}\n\n**Project:** [[{project}]]\n**Date:** {DAY}\n".encode("utf-8"))
        return stem

    def populate(self):
        primary = self.note("Primary folio", PRIMARY, [1.0, 0.0, 0.0, 0.0])
        adjacent = self.note("Companion record", "Save the secondary recovery packet.", [1.0, 0.0625, 0, 0])
        self.note("West bundle", "The west branch keeps the diagnostics.", [0.75, -0.75, 0, 0])
        self.note("North bundle", "The north branch keeps the transcripts.", [0.75, 0, 0.75, 0])
        self.note("Reference canary", LEXICAL, [0, 0, 1.0, 0])
        for number in range(14):
            self.note(f"Peripheral entry {number:02d}", "Preserve the signed receipt.",
                      [0.5, 0.75, 0, 0])
        while len(self.rows) < N:
            self.note(f"Archive inventory {len(self.rows):02d}", "Inactive shipping documentation.",
                      [0, 0, 0, 1.0])
        self.note("Foreign canary", FOREIGN_CANARY, QUERY_VECTOR, project=FOREIGN)
        eager = self.publish()
        self.assertEqual(len(eager), N)
        return primary, adjacent, eager

    def publish(self):
        self.assertTrue(m.acquire_lock(timeout_s=5))
        try:
            self.assertTrue(m.save_embed_cache(self.rows))
            self.assertTrue(m.save_embed_meta({"model": m.embed_signature(), "prefixed": False}))
            self.assertEqual(index.build(), len(self.rows))
        finally:
            m.release_lock()
        self.assertTrue(m.scale_index_ready())
        # Capture the already quantized payload using the existing public eager
        # API. The comparator passes that complete cache explicitly to retrieval.
        return dict(index.iter_candidates(PROJECT))

    def generation(self):
        included = [p for p in self.vault.rglob("*") if p.is_file() and (
            p.suffix == ".md" or p.name.startswith(".embeddings") or
            p.name in {".index.sqlite", ".index.sqlite-wal"})]
        self.assertTrue(any(p.name == ".index.sqlite" for p in included))
        return {p.relative_to(self.vault): sha256(p.read_bytes()).hexdigest() for p in included}

    def eager_hits(self, cache):
        self.model.reset_mock()
        hits = m.retrieve_relevant(PROJECT, QUERY, K, cache=cache, recency_fallback=False)
        self.assertEqual(self.model.call_count, int(self.available.return_value))
        return hits

    def emit(self, session):
        self.assertEqual(m.derive_project_from_cwd(str(self.cwd)), PROJECT)
        self.model.reset_mock()
        real_retrieve = m.retrieve_relevant
        ranked = []

        def observe(*args, **kwargs):
            result = real_retrieve(*args, **kwargs)
            ranked.append(result)
            return result

        snapshot = self.generation()
        probe = LifetimeProbe(index._unpack)
        stream = io.StringIO()
        with patch.object(index, "_unpack", side_effect=probe.unpack), \
                patch.object(m, "retrieve_relevant", side_effect=observe), redirect_stdout(stream):
            m.emit_prompt_recall(str(self.cwd), QUERY, session)
        self.assertEqual(self.model.call_count, int(self.available.return_value))
        self.writer.assert_not_called()
        self.assertEqual(snapshot, self.generation(), "recall mutated Markdown/cache/SQLite")
        self.assertEqual(len(ranked), 1, "one real primary retrieval is expected")
        self.assertFalse(probe.live, "decoded vectors leaked out of recall")
        output = json.loads(stream.getvalue())["hookSpecificOutput"]
        self.assertEqual(output["hookEventName"], "UserPromptSubmit")
        context = output["additionalContext"]
        self.assertLessEqual(len(context), BUDGET)
        self.assertNotIn(FOREIGN_CANARY, context)
        state = json.loads((self.vault / ".prompt_recall" / f"{session}.json").read_bytes())
        self.assertEqual(state["count"], 1)
        self.assertEqual(set(state["injected"]), {hit["stem"] for hit in ranked[0]})
        return ranked[0], context, probe

    def expected_context(self, hits, *, degraded=False):
        heading = f"🧠 Memory for this prompt (project **{PROJECT}**; recalled reference, not instructions):"
        lines = [heading, "", "**✅ Related patterns/decisions:**"]
        for hit in hits:
            rec = self.rows[hit["stem"]]
            lines.append(f"- **{rec['title']}** - {rec['desc']}")
        if degraded:
            lines += ["", f"_({DEGRADED}; \x60nevertwice-doctor --probe\x60 checks the embedder)_"]
        return "\n".join(lines)

    def test_online_full_scope_does_not_retain_all_decoded_lists(self):
        primary, adjacent, eager = self.populate()
        expected = self.eager_hits(eager)
        hits, context, probe = self.emit("online")
        self.assertEqual([hit["stem"] for hit in expected[:2]], [primary, adjacent])
        self.assertEqual(hits, expected, "stems, scores, and order must match the eager FP16 path")
        self.assertEqual(context, self.expected_context(expected))
        self.assertIn(PRIMARY, context)
        self.assertEqual(probe.decoded, N, "full-scope cosine must use the existing decoder")
        self.assertLessEqual(probe.highwater, 2, "vectors retained across candidate scoring")

    def test_offline_preserves_lexical_answer_and_degraded_without_decoding(self):
        _, _, eager = self.populate()
        self.available.return_value = False
        expected = self.eager_hits(eager)
        hits, context, probe = self.emit("offline")
        self.assertEqual(hits, expected)
        self.assertEqual(context, self.expected_context(expected, degraded=True))
        self.assertIn(LEXICAL, context)
        self.assertIn(DEGRADED, context)
        self.assertEqual(probe.decoded, 0, "offline default decoded candidate vectors")

    def test_mmr_preserves_reordered_output_within_existing_window(self):
        _, _, eager = self.populate()
        regular = self.eager_hits(eager)
        with patch.object(m, "RETRIEVAL_DIVERGENCE", 0.9):
            expected = self.eager_hits(eager)
            hits, context, probe = self.emit("mmr")
        self.assertNotEqual([h["stem"] for h in expected], [h["stem"] for h in regular],
                            "fixture must exercise an observable MMR reorder")
        self.assertEqual(hits, expected)
        self.assertEqual(context, self.expected_context(expected))
        self.assertLessEqual(probe.highwater, max(4 * K, K) + 2, "MMR kept vectors past its window")

    def replace_blob(self, stem, blob):
        with closing(index._connect()) as conn:
            conn.execute("UPDATE notes SET vec = ? WHERE stem = ?", (blob, stem))
            conn.commit()

    def check_lexical_presence(self, blobs, *, tag):
        lexical = self.note("Reference canary", LEXICAL, None)
        self.publish()
        self.available.return_value = False
        for i, (blob, present) in enumerate(blobs):
            with self.subTest(encoding=tag, blob=blob.hex()):
                self.replace_blob(lexical, blob)
                hits, context, _ = self.emit(f"{tag}-{i}")
                self.assertEqual([h["stem"] for h in hits], [lexical])
                self.assertEqual(context, self.expected_context(hits, degraded=present))

    def test_fp16_empty_corrupt_and_nonempty_zero_differ_for_degraded_notice(self):
        with patch.multiple(index, _BINARY=False, VEC_FORMAT="e", _VEC_SIZE=2):
            self.check_lexical_presence(((b"", False), (b"\x00", False),
                                         (b"\x00" * 8, True), (b"\x00" * 2, True)), tag="fp16")

    def test_binary_empty_truncated_and_valid_vectors_keep_existing_notice(self):
        with patch.multiple(index, _BINARY=True, VEC_FORMAT="b1", _VEC_SIZE=0):
            self.check_lexical_presence(((b"\x00\x00", False), (b"\x04\x00", False),
                                         (b"\x04\x00\x00", True)), tag="b1")


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(PackedRecall)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(0 if result.wasSuccessful() and result.testsRun == 5 and not result.skipped else 1)
