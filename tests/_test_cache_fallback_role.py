"""Preserve assistant-only context from the authoritative cache snapshot."""
from contextlib import closing
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = next(parent for parent in HERE.parents if (parent / "tests" / "_env_guard.py").is_file())
sys.path[:0] = [str(ROOT / "tests"), str(ROOT)]
import _env_guard  # noqa: F401,E402 - isolate before product imports
import _test_packed_recall as packed  # noqa: E402
from nevertwice import episodic_store as episodes, index_sqlite as index, memory_hook as m  # noqa: E402


PROJECT = packed.PROJECT
QUESTION = "Which connector was selected for basinlock678?"
MARKER = "Quartzite."


class CacheFallbackRole(unittest.TestCase):
    def setUp(self):
        self.fixture = packed.PackedRecall()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.connect = index._connect
        day = packed.DAY
        self.head, self.child = (f"episode-{day}-fallback-role-{i}" for i in range(2))
        self.tail = f"episode-{day}-fallback-archive-0"
        frame = f"[Date: {day}] [Assistant context — NOT a confirmed user fact] "
        linked = [
            (self.head, "pattern", PROJECT, "Earlier question",
             frame + "The selected connector for basinlock678 was discussed.", "", 0.55),
            (self.child, "pattern", PROJECT, "Tentative reply", frame + MARKER, "", 0.55),
        ]
        archive = [(self.tail, "pattern", PROJECT, "Archive note",
                    frame + "An archive mentions basinlock678. " + "Inactive inventory. " * 12,
                    "", 0.55)]
        episodes.persist(self.fixture.vault, "fallback-role-captured", PROJECT, linked, {})
        episodes.persist(self.fixture.vault, "fallback-role-archive", PROJECT, archive, {})
        self.fixture.rows.update(episodes.load(self.fixture.vault))
        self.confirmed = self.fixture.note("Canonical selection",
                                           "The selected connector for basinlock678 is cobalt.", None)
        confirmed = self.fixture.rows.pop(self.confirmed)
        self.fixture.publish()
        self.cache = m.load_embed_cache()
        self.assertEqual(set(self.cache), {self.head, self.child, self.tail})
        columns = "stem,project,ntype,title,descr,prevention,recurrence,resolved,confidence,salience,dim,vec"
        with closing(self.connect()) as writer:
            writer.execute(f"INSERT INTO notes({columns}) VALUES ({','.join('?' * 12)})",
                           index._row(self.confirmed, confirmed))
            writer.commit()
        self.assertFalse(m._sibling("evidence").allows_assistant_evidence(QUESTION))
        self.assertFalse(m._tokens(QUESTION) & m._tokens(MARKER))

    @staticmethod
    def retrieve(cache=None):
        return m.retrieve_relevant(PROJECT, QUESTION, 2, cache=cache, expand_hops=0,
                                   graph_expand=0, recency_fallback=False)

    def assert_context(self, hits, message=""):
        self.assertEqual([hit["stem"] for hit in hits], [self.head, self.child], message)
        child = hits[1]
        self.assertEqual(child["context_of"], self.head)
        self.assertEqual(child["score"], 0.0)
        self.assertIn("NOT a confirmed user fact", child["description"])
        self.assertIn(MARKER, child["description"])

    def test_implicit_cache_generation_also_owns_assistant_only_context(self):
        vector = list(packed.QUERY_VECTOR)
        with patch.object(m, "embed_text", return_value=vector) as healthy_embed:
            self.assertEqual([h["stem"] for h in self.retrieve()], [self.confirmed])
        healthy_embed.assert_called_once()
        original_meta = index.index_meta()
        for field, incompatible in (("model", "ollama:older-fallback-fixture"), ("vec_format", "b1")):
            with self.subTest(stale=field):
                with closing(self.connect()) as writer:
                    writer.execute("UPDATE meta SET value=? WHERE key=?", (incompatible, field))
                    writer.commit()
                try:
                    with patch.object(m, "embed_text", return_value=vector) as explicit_embed:
                        explicit = self.retrieve(cache=self.cache)
                    explicit_embed.assert_called_once()
                    self.assert_context(explicit)

                    load = m.load_embed_cache
                    events, late_sql = [], []

                    def cache_read(*args, **kwargs):
                        events.append("cache")
                        return load(*args, **kwargs)

                    def query_embedding(text, *, kind, timeout, project):
                        self.assertEqual((text, project), (QUESTION, PROJECT))
                        events.append("embed")
                        return vector

                    def trace_connect(*args, **kwargs):
                        connection = self.connect(*args, **kwargs)
                        if "embed" in events:
                            connection.set_trace_callback(late_sql.append)
                        return connection

                    generation = self.fixture.generation()
                    with patch.object(index, "_connect", side_effect=trace_connect), \
                            patch.object(m, "load_embed_cache", side_effect=cache_read), \
                            patch.object(m, "embed_text", side_effect=query_embedding):
                        implicit = self.retrieve()
                    self.assertEqual(events, ["cache", "embed"])
                    self.assertEqual(self.fixture.generation(), generation)
                    self.assert_context(implicit, f"implicit cache context changed after SQL: {late_sql!r}")
                    self.assertEqual(implicit, explicit)
                    self.assertEqual(late_sql, [])
                finally:
                    with closing(self.connect()) as writer:
                        writer.execute("UPDATE meta SET value=? WHERE key=?", (original_meta[field], field))
                        writer.commit()
        self.fixture.writer.assert_not_called()


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(CacheFallbackRole)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(0 if result.wasSuccessful() and result.testsRun == 1 and not result.skipped else 1)
