"""Same-project recall keeps its SQLite generation through inference and MMR."""
from contextlib import closing
from pathlib import Path
import sqlite3
import struct
import sys
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = next(parent for parent in HERE.parents if (parent / "tests" / "_env_guard.py").is_file())
sys.path[:0] = [str(ROOT / "tests"), str(ROOT)]
import _env_guard  # noqa: F401,E402 - isolate before project imports
import _test_packed_recall as packed  # noqa: E402 - reuse the frozen fixture, not its tests
from nevertwice import episodic_store, index_sqlite as index, memory_hook as m  # noqa: E402


PROJECT = packed.PROJECT
Q = packed.QUERY


def stems(hits):
    return [hit["stem"] for hit in hits]


class PackedIntegration(unittest.TestCase):
    def setUp(self):
        self.fixture = packed.PackedRecall()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.connect = index._connect

    @staticmethod
    def retrieve(query=Q, k=3):
        return m.retrieve_relevant(PROJECT, query, k, cache=None, expand_hops=0,
                                   graph_expand=0, recency_fallback=False)

    def assert_unshared_query(self):
        for stem, record in self.fixture.rows.items():
            searchable = f"{stem} {record['title']} {record['desc']} {record.get('prevention', '')}"
            self.assertFalse(m._tokens(Q) & m._tokens(searchable), f"unexpected BM25 signal for {stem}")

    def retrieve_across_commit(self, update, *, query=Q, k=3):
        before, after, late_sql = [], [], []
        committed = False

        def observed_reader(*args, **kwargs):
            connection = self.connect(*args, **kwargs)
            (after if committed else before).append(connection)
            if committed:
                connection.set_trace_callback(late_sql.append)
            return connection

        def embedder(text, *, kind, timeout, project):
            nonlocal committed
            self.assertEqual((text, project), (query, PROJECT))
            self.assertFalse(committed, "second query embedding attempted")
            self.assertTrue(before, "fixture must exercise a SQLite reader")
            for reader in before:
                with self.assertRaisesRegex(sqlite3.ProgrammingError, "closed"):
                    reader.execute("SELECT 1")
            with closing(self.connect()) as writer:
                self.assertEqual(writer.execute("PRAGMA journal_mode").fetchone(), ("wal",))
                writer.execute("BEGIN IMMEDIATE")
                update(writer)
                writer.commit()
            committed = True
            return list(packed.QUERY_VECTOR)

        with patch.object(index, "_connect", side_effect=observed_reader), \
                patch.object(m, "embed_text", side_effect=embedder) as fake_embedding, \
                patch.object(m, "load_embed_cache", side_effect=AssertionError("unexpected cache fallback")):
            hits = self.retrieve(query, k)
        fake_embedding.assert_called_once()
        self.assertTrue(committed)
        for reader in after:
            with self.assertRaisesRegex(sqlite3.ProgrammingError, "closed"):
                reader.execute("SELECT 1")
        return hits, late_sql

    def test_mmr_uses_pre_embedding_vectors_after_same_stem_updates(self):
        a = self.fixture.note("Alfa folio", "Read the amber receipt.", [1, 0, 0, 0])
        b = self.fixture.note("Beta folio", "Read the copper receipt.", [1, 0.0625, 0, 0])
        c = self.fixture.note("Gamma folio", "Read the lapis receipt.", [0.75, -0.75, 0, 0])
        for i in range(3):
            self.fixture.note(f"Archived folio {i}", "Inactive parcel manifest.", [0, 0, 0, 1])
        self.assert_unshared_query()
        self.fixture.publish()

        def swap_vectors(writer):
            writer.execute("UPDATE notes SET vec=? WHERE stem=?", (struct.pack("<4e", 0.75, -0.75, 0, 0), b))
            writer.execute("UPDATE notes SET vec=? WHERE stem=?", (struct.pack("<4e", 1, 0.0625, 0, 0), c))
            writer.execute("INSERT INTO meta(key,value) VALUES ('integration_epoch','after-embedding')")

        # Relevance is A, B, C. With divergence 0.9, C is sufficiently less similar
        # to A to outrank B in MMR. Swapping B/C vectors reverses that choice.
        self.assertEqual(stems(self.retrieve()), [a, b, c])
        with patch.object(m, "RETRIEVAL_DIVERGENCE", 0.9):
            before, late_reads = self.retrieve_across_commit(swap_vectors)
            self.assertEqual(stems(before), [a, c, b])
            self.assertEqual(late_reads, [], "MMR reopened SQLite after the captured generation")
            self.assertEqual(stems(self.retrieve()), [a, b, c])
        self.fixture.writer.assert_not_called()

    def test_assistant_only_context_is_decided_by_captured_scope(self):
        day = packed.DAY
        query = "Which beacon was selected for toruslock467?"
        prefix = f"[Date: {day}] [Assistant context — NOT a confirmed user fact] "
        head, child = (f"episode-{day}-candidate-scope-{i}" for i in range(2))
        tail = f"episode-{day}-archive-scope-0"
        drafts = [
            (head, "pattern", PROJECT, "Workshop question",
             prefix + "The selected beacon for toruslock467 was discussed.", "", 0.55),
            (child, "pattern", PROJECT, "Tentative answer", prefix + "Obsidian.", "", 0.55),
        ]
        other = [(tail, "pattern", PROJECT, "Archive note",
                  prefix + "An archive mentions toruslock467. " + "Inactive paperwork. " * 12,
                  "", 0.55)]
        episodic_store.persist(self.fixture.vault, "captured-episode", PROJECT, drafts, {})
        episodic_store.persist(self.fixture.vault, "archive-episode", PROJECT, other, {})
        self.fixture.rows.update(episodic_store.load(self.fixture.vault))
        self.assertEqual(set(self.fixture.rows), {head, child, tail})
        self.fixture.publish()
        self.assertFalse(m._sibling("evidence").allows_assistant_evidence(query))
        self.assertFalse(m._tokens("Obsidian.") & m._tokens(query))
        with patch.object(m, "embed_text", return_value=list(packed.QUERY_VECTOR)) as steady_embedding:
            self.assertEqual(stems(self.retrieve(query, 2)), [head, child])
        steady_embedding.assert_called_once()
        inserted = []

        def publish_confirmed(writer):
            confirmed = self.fixture.note("Canonical selection",
                                          "The selected beacon for toruslock467 is cobalt.", None)
            columns = ("stem,project,ntype,title,descr,prevention,recurrence,resolved,"
                       "confidence,salience,dim,vec")
            writer.execute(f"INSERT INTO notes({columns}) VALUES ({','.join('?' * 12)})",
                           index._row(confirmed, self.fixture.rows[confirmed]))
            inserted.append(confirmed)

        hits, late_reads = self.retrieve_across_commit(publish_confirmed, query=query, k=2)
        with patch.object(m, "embed_text", return_value=list(packed.QUERY_VECTOR)) as next_embedding:
            self.assertEqual(stems(self.retrieve(query, 2)), inserted)
        next_embedding.assert_called_once()
        self.assertEqual(stems(hits), [head, child], f"captured child was replaced after SQL {late_reads!r}")
        self.assertEqual(hits[1]["context_of"], head)
        self.assertEqual(hits[1]["score"], 0.0)
        self.assertIn("NOT a confirmed user fact", hits[1]["description"])
        self.assertIn("Obsidian.", hits[1]["description"])
        self.assertEqual(late_reads, [], "context eligibility reread SQLite after capture")

        self.fixture.writer.assert_not_called()

    def test_incompatible_sql_stamp_falls_back_as_one_generation_before_embedding(self):
        from_cache = self.fixture.note("Amber folio", "Keep the archived receipt.", [1, 0, 0, 0])
        from_sql = self.fixture.note("Cedar folio", "Keep the indexed receipt.", [0, 1, 0, 0])
        self.assert_unshared_query()
        self.fixture.publish()
        self.fixture.replace_blob(from_cache, struct.pack("<4e", 0, 1, 0, 0))
        self.fixture.replace_blob(from_sql, struct.pack("<4e", 1, 0, 0, 0))
        self.assertEqual(stems(self.retrieve()), [from_sql])
        meta = index.index_meta()
        load, embed = m.load_embed_cache, m.embed_text

        for field, stale in (("model", "ollama:incompatible-fixture"), ("vec_format", "b1"),
                             ("lex_format", "morph1" if index.LEX_FORMAT == "raw" else "raw")):
            with self.subTest(stale=field):
                events = []

                def cache_read(*args, **kwargs):
                    events.append("cache")
                    return load(*args, **kwargs)

                def query_embedding(*args, **kwargs):
                    events.append("embed")
                    return embed(*args, **kwargs)

                with closing(self.connect()) as writer:
                    writer.execute("UPDATE meta SET value=? WHERE key=?", (stale, field))
                    writer.commit()
                try:
                    with patch.object(m, "load_embed_cache", side_effect=cache_read), \
                            patch.object(m, "embed_text", side_effect=query_embedding):
                        hits = self.retrieve()
                    self.assertEqual(stems(hits), [from_cache])
                    self.assertEqual(events, ["cache", "embed"])
                finally:
                    with closing(self.connect()) as writer:
                        writer.execute("UPDATE meta SET value=? WHERE key=?", (meta[field], field))
                        writer.commit()
        self.fixture.writer.assert_not_called()


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(PackedIntegration)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(0 if result.wasSuccessful() and result.testsRun == 3 and not result.skipped else 1)
