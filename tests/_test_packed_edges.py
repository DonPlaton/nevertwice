"""Preserve SQLite fallback, confidence membership, and optional ranker behavior."""
from contextlib import closing, redirect_stdout
import io
from pathlib import Path
import struct
import sys
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = next(parent for parent in HERE.parents if (parent / "tests" / "_env_guard.py").is_file())
sys.path[:0] = [str(ROOT / "tests"), str(ROOT)]
import _env_guard  # noqa: F401,E402  isolate before product import
import _test_packed_recall as packed  # noqa: E402  composition avoids loading its tests here
from nevertwice import index_sqlite as index, memory_hook as m  # noqa: E402


class PackedEdges(unittest.TestCase):
    def setUp(self):
        self.fixture = packed.PackedRecall()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()

    def assert_order(self, hits, stems):
        self.assertEqual([hit["stem"] for hit in hits], stems)

    def dynamic_values(self, fmt, cases):
        binary = fmt == "b1"
        with patch.multiple(index, _BINARY=binary, VEC_FORMAT=fmt, _VEC_SIZE=0 if binary else 2):
            # Both files are live, but only one belongs to each vector generation.
            from_cache = self.fixture.note("Amber folio", "Read the archived recovery card.", [1, 0, 0, 0])
            from_sql = self.fixture.note("Cedar folio", "Read the indexed recovery card.", [0, 1, 0, 0])
            carrier = self.fixture.note("Incidental record", "Metadata unrelated to the query.", None)
            query_tokens = m._tokens(packed.QUERY)
            for record in self.fixture.rows.values():
                self.assertFalse(query_tokens & m._tokens(f"{record['title']} {record['desc']}"))
            self.fixture.publish()
            self.fixture.replace_blob(from_cache, index._pack([-1, 1, 1, 1]))
            self.fixture.replace_blob(from_sql, index._pack([1, 1, 1, 1]))
            load = m.load_embed_cache
            embed = m.embed_text
            for i, (value, sql_type, fallback) in enumerate(cases):
                with self.subTest(format=fmt, value=value):
                    self.fixture.replace_blob(carrier, value)
                    with closing(index._connect()) as con:
                        observed = con.execute("SELECT typeof(vec) FROM notes WHERE stem=?", (carrier,)).fetchone()
                    self.assertEqual(observed, (sql_type,))
                    events = []

                    def cache_read(*args, **kwargs):
                        events.append("cache")
                        return load(*args, **kwargs)

                    def query_embedding(*args, **kwargs):
                        events.append("query_embedding")
                        return embed(*args, **kwargs)

                    with patch.object(m, "load_embed_cache", side_effect=cache_read), \
                            patch.object(m, "embed_text", query_embedding):
                        hits, context, _ = self.fixture.emit(f"type-{fmt}-{i}")
                    expected = from_cache if fallback else from_sql
                    self.assert_order(hits, [expected])
                    self.assertEqual(context, self.fixture.expected_context(hits))
                    self.assertEqual(events, ["cache", "query_embedding"] if fallback else ["query_embedding"])
                    self.assertEqual(m._RECALL_LAST["semantic"], "ok")

    def test_fp16_dynamic_storage_preserves_empty_and_whole_cache_fallback(self):
        self.dynamic_values("e", ((None, "null", False), (0, "integer", False), ("", "text", False),
                                  ("bad", "text", True), (17, "integer", True)))

    def test_binary_dynamic_storage_preserves_empty_and_whole_cache_fallback(self):
        self.dynamic_values("b1", ((None, "null", True), (0, "integer", True), ("", "text", False),
                                   ("bad", "text", True), (17, "integer", True)))

    def test_background_keeps_nonempty_bad_decodes_and_excludes_empty(self):
        anchors = [self.fixture.note(f"Folio {suffix}", f"Retain the {suffix} receipt.", [1, 0, 0, 0])
                   for suffix in ("alfa", "bravo", "charlie", "delta")]
        blobs = {
            "nan": struct.pack("<4e", float("nan"), 0, 0, 0),
            "infinity": struct.pack("<4e", float("inf"), 0, 0, 0),
            "short": struct.pack("<e", 1.0),
            "zero": bytes(8),
        }
        invalid = {self.fixture.note(f"Peripheral {tag}", "Inactive book inventory.", [0, 0, 0, 1]): blob
                   for tag, blob in blobs.items()}
        self.fixture.note("Empty carrier", "Inactive shipment ledger.", None)
        for record in self.fixture.rows.values():
            self.assertFalse(m._tokens(packed.QUERY) & m._tokens(f"{record['title']} {record['desc']}"))
        self.fixture.publish()
        for stem, blob in invalid.items():
            self.fixture.replace_blob(stem, blob)

        with patch.object(m, "load_embed_cache", side_effect=AssertionError("unexpected cache fallback")), \
                patch.object(m, "_low_confidence", wraps=m._low_confidence) as gate:
            hits, context, _ = self.fixture.emit("nonempty-background")
            gate.assert_called_once_with([1.0] * 4 + [0.0] * 4)
            self.assert_order(hits, anchors[:packed.K])
            self.assertIn("Retain the alfa receipt.", context)
            self.assertEqual(m._RECALL_LAST["semantic"], "ok")

            # Four parallel vectors alone have no margin over their median.
            for stem in invalid:
                self.fixture.replace_blob(stem, b"")
            before = self.fixture.generation()
            gate.reset_mock()
            self.fixture.model.reset_mock()
            stdout = io.StringIO()
            with redirect_stdout(stdout):
                m.emit_prompt_recall(str(self.fixture.cwd), packed.QUERY, "empty-background")
            gate.assert_called_once_with([1.0] * 4)
            self.assertEqual(self.fixture.model.call_count, 1)
            self.assertEqual(m._RECALL_LAST["semantic"], "abstained:low_confidence")
            self.assertEqual(stdout.getvalue(), "")
            self.assertFalse((self.fixture.vault / ".prompt_recall" / "empty-background.json").exists())
            self.assertEqual(self.fixture.generation(), before)

    def test_rrf_preserves_tied_dense_candidate_and_calibrated_differs(self):
        primary, adjacent, eager = self.fixture.populate()
        west = m.typed_stem(packed.DAY, packed.PROJECT, "pattern", "West bundle")
        lexical = m.typed_stem(packed.DAY, packed.PROJECT, "pattern", "Reference canary")
        calibrated = self.fixture.eager_hits(eager)
        self.assert_order(calibrated, [primary, adjacent, lexical])
        with patch.multiple(m, RETRIEVAL_FUSION="rrf", RETRIEVAL_SEM_WEIGHT=2.0):
            expected = self.fixture.eager_hits(eager)
            hits, context, _ = self.fixture.emit("rrf")
        self.assert_order(expected, [primary, adjacent, west])
        self.assertEqual(hits, expected)
        self.assertEqual(context, self.fixture.expected_context(expected))

    def test_posterior_preserves_recurrence_driven_rank_change(self):
        primary, adjacent, _ = self.fixture.populate()
        west = m.typed_stem(packed.DAY, packed.PROJECT, "pattern", "West bundle")
        self.fixture.rows[west]["recurrence"] = 8
        eager = self.fixture.publish()
        with patch.multiple(m, RETRIEVAL_FUSION="rrf", RETRIEVAL_SEM_WEIGHT=2.0,
                            RETRIEVAL_RECUR_RRF_BOOST=0.0, POST_W={"rel": 1.0, "freq": 0.3, "sal": 1.0}):
            self.assert_order(self.fixture.eager_hits(eager), [primary, adjacent, west])
            with patch.object(m, "RANKER", "posterior"):
                expected = self.fixture.eager_hits(eager)
                hits, context, _ = self.fixture.emit("posterior")
        self.assert_order(expected, [west, primary, adjacent])
        self.assertEqual(hits, expected)
        body = self.fixture.rows[west]["desc"]
        expected_context = self.fixture.expected_context(expected).replace(body, body + "  _(×8)_", 1)
        self.assertEqual(context, expected_context)

    def test_offline_mmr_preserves_vector_driven_reordering(self):
        first = self.fixture.note("Alfa certificate", "Quartz fencing instruction. Quartz fencing instruction.",
                                  [1, 0, 0, 0])
        near = self.fixture.note("Beta certificate", "Quartz fencing instruction.", [1, 0, 0, 0])
        far = self.fixture.note("Gamma certificate", "Quartz sidelight.", [0, 1, 0, 0])
        for i in range(16):
            self.fixture.note(f"Archived report {i:02}", "Inactive shipping manifest.", [0, 0, 1, 0])
        eager = self.fixture.publish()
        self.fixture.available.return_value = False
        self.assert_order(self.fixture.eager_hits(eager), [first, near, far])
        with patch.object(m, "RETRIEVAL_DIVERGENCE", 0.9):
            expected = self.fixture.eager_hits(eager)
            hits, context, _ = self.fixture.emit("offline-mmr")
        self.assert_order(expected, [first, far, near])
        self.assertEqual(hits, expected)
        self.assertEqual(context, self.fixture.expected_context(expected, degraded=True))


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(PackedEdges)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(0 if result.wasSuccessful() and result.testsRun == 6 and not result.skipped else 1)
