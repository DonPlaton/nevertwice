"""A successful promotion retirement publishes its real SQLite deletions."""

from contextlib import closing
from pathlib import Path
import sqlite3
import sys
import unittest


ROOT = next(parent for parent in Path(__file__).resolve().parents
            if (parent / "tests" / "_env_guard.py").is_file())
sys.path[:0] = [str(ROOT / "tests"), str(ROOT)]
import _env_guard  # noqa: F401, E402 - isolate before engine import
from _sandbox import make_sandbox  # noqa: E402


NETWORK_ATTEMPTS = []


def deny_network(event, args):
    if event in {"socket.connect", "socket.getaddrinfo"}:
        NETWORK_ATTEMPTS.append(event)
        raise AssertionError(f"Retirement test attempted {event}")


sys.addaudithook(deny_network)
from nevertwice import index_sqlite as index, memory_hook as m, principles  # noqa: E402


TABLES = ("notes", "notes_fts", "note_entities", "note_relations", "note_etype")
GRAPH_TABLES = TABLES[2:]
QUERY = "velvet caliper certification"
SOURCE_DATE = "2026-01-13"


class RetirementSQL(unittest.TestCase):
    def setUp(self):
        self.vault = make_sandbox(m, "nw-f9-retirement-", offline=True)
        self.addCleanup(self.assertEqual, NETWORK_ATTEMPTS, [])
        self.assertEqual(m.VAULT, self.vault)
        self.assertIs(principles.m, m)
        self.assertIs(m._scale_index(), index)
        self.assertEqual(index.db_path().parent, self.vault)
        self.assertTrue(m.acquire_lock(timeout_s=1))
        try:
            self.retired = self.seed_note(m.UNIVERSAL_PROJECT, "Velvet caliper certification", "caliper")
            self.kept = self.seed_note("sciencefixture", "Copper notebook inventory", "notebook")
            self.records = {path.stem: self.cache_record(path) for path in (self.retired, self.kept)}
            self.assertTrue(m.save_embed_cache(self.records))
            self.assertTrue(m.save_embed_meta({"model": m.embed_signature(), "prefixed": False}))
        finally:
            m.release_lock()
        self.assertFalse(index.db_path().exists(), "The fixture must not accidentally build the index")

    def seed_note(self, project, title, entity):
        stem = m.write_typed_note("Patterns", {"title": title, "description": title + " review checklist."},
                                  project, SOURCE_DATE, [], "pattern")
        self.assertTrue(stem)
        path = self.vault / "Patterns" / f"{stem}.md"
        fields = {"sources": ["missing-source"], "entities": [entity],
                  "relations": [{"rel": "requires", "target": "review"}],
                  "entity_types": {entity: "method"}}
        m.write_atomic(path, m._stamp_frontmatter(path.read_text(encoding="utf-8"), fields))
        return path

    def cache_record(self, path):
        fields, body = m._read_frontmatter(path.read_text(encoding="utf-8"))
        title, desc, prevention = m._parse_note_body(body.splitlines())
        return {"project": fields["project"], "ntype": "pattern", "title": title,
                "desc": desc, "prevention": prevention, "vec": [1.0, 0.0]}

    def build_full_index(self):
        self.assertEqual(index.build(), 2)
        self.assertTrue(m.scale_index_ready())
        for table, rows in self.rows(TABLES).items():
            self.assertEqual({row[0] for row in rows}, {self.retired.stem, self.kept.stem}, table)

    def rows(self, tables):
        with closing(sqlite3.connect(index.db_path())) as connection:
            return {table: connection.execute(f"SELECT * FROM {table} ORDER BY stem").fetchall()
                    for table in tables}

    def table_names(self):
        with closing(sqlite3.connect(index.db_path())) as connection:
            return {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}

    def install_delete_failure(self):
        with closing(sqlite3.connect(index.db_path())) as connection, connection:
            stem_literal, = connection.execute("SELECT quote(?)", (self.retired.stem,)).fetchone()
            connection.execute("CREATE TRIGGER deny_retired_delete BEFORE DELETE ON note_etype "
                               f"WHEN OLD.stem = {stem_literal} BEGIN "
                               "SELECT RAISE(ABORT, 'F9 fixture denied DELETE'); END")

    def assert_archive_and_cache(self, canonical_before, kept_before, kept_cache):
        self.assertFalse(self.retired.exists())
        archived = self.retired.parent / "Archive" / "Superseded" / self.retired.name
        self.assertEqual(archived.read_bytes(), canonical_before)
        self.assertEqual(self.kept.read_bytes(), kept_before)
        m._forget_memo()
        self.assertEqual(m.load_embed_cache(), {self.kept.stem: kept_cache})

    def retired_publication(self, *, remove_json_first):
        self.build_full_index()
        canonical_before, kept_before = self.retired.read_bytes(), self.kept.read_bytes()
        kept_cache = dict(m.load_embed_cache()[self.kept.stem])
        before = self.rows(TABLES)
        hits = m.retrieve_cross_project("sciencefixture", QUERY, mode="universal")
        self.assertEqual([hit["stem"] for hit in hits], [self.retired.stem], "SQL row must be observable")
        if remove_json_first:
            self.assertTrue(m.acquire_lock(timeout_s=1))
            try:
                current = m.load_embed_cache()
                self.assertIsNotNone(current.pop(self.retired.stem))
                self.assertTrue(m.save_embed_cache(current, delete=[self.retired.stem]))
            finally:
                m.release_lock()
            self.assertNotIn(self.retired.stem, m.load_embed_cache())
            self.assertEqual(self.rows(TABLES), before, "Only JSON should be missing before retirement")

        result = principles.promote(apply=True)
        self.assertEqual((result["retired"], result["retired_stems"]), (1, [self.retired.stem]))
        self.assert_archive_and_cache(canonical_before, kept_before, kept_cache)
        expected = {table: [row for row in rows if row[0] == self.kept.stem] for table, rows in before.items()}
        with self.subTest(surface="ready SQL projection"):
            self.assertTrue(m.scale_index_ready())
            self.assertEqual(self.rows(TABLES), expected)
        with self.subTest(surface="public universal recall"):
            self.assertEqual(m.retrieve_cross_project("sciencefixture", QUERY, mode="universal"), [])

    def test_standalone_removes_all_sql_projections_for_retired_note(self):
        self.retired_publication(remove_json_first=False)

    def test_standalone_prunes_a_retired_note_missing_only_from_json(self):
        self.retired_publication(remove_json_first=True)

    def test_retirement_reports_real_sql_failure_and_keeps_canonical_archive(self):
        self.build_full_index()
        canonical_before, kept_before = self.retired.read_bytes(), self.kept.read_bytes()
        kept_cache = dict(m.load_embed_cache()[self.kept.stem])
        before = self.rows(TABLES)
        self.install_delete_failure()

        with self.subTest(surface="publication report"):
            with self.assertRaisesRegex(m.CacheWriteUnavailable, r"(?i)search|index"):
                principles.promote(apply=True)
        self.assertFalse(m._lock_file().exists(), "The standalone writer must release its lease on failure")
        self.assert_archive_and_cache(canonical_before, kept_before, kept_cache)
        self.assertEqual(self.rows(TABLES), before, "A failed SQL deletion must roll back its entire transaction")

    def test_shared_delete_propagates_error_and_rolls_back_all_stems(self):
        self.build_full_index()
        before = self.rows(TABLES)
        self.install_delete_failure()
        with self.subTest(surface="real SQL error"):
            with self.assertRaisesRegex(sqlite3.Error, "F9 fixture denied DELETE"):
                index.delete([self.kept.stem, self.retired.stem])
        with self.subTest(surface="transaction rollback"):
            self.assertEqual(self.rows(TABLES), before)

    def test_pure_delete_sync_prunes_an_existing_graph_only_index(self):
        self.assertEqual(index.reindex_graph(), 6)
        self.assertTrue(index.graph_index_ready())
        self.assertFalse(index.index_exists())
        original_tables = self.table_names()
        before = self.rows(GRAPH_TABLES)
        expected = {table: [row for row in rows if row[0] == self.kept.stem] for table, rows in before.items()}
        self.assertTrue(m.sync_scale_index(delete=[self.retired.stem]))
        self.assertEqual(self.table_names(), original_tables, "A targeted delete needs no rebuild")
        self.assertEqual(self.rows(GRAPH_TABLES), expected)

    def test_shared_delete_keeps_legacy_absent_tables_compatible(self):
        self.build_full_index()
        with closing(sqlite3.connect(index.db_path())) as connection, connection:
            for table in TABLES[1:]:
                connection.execute(f"DROP TABLE {table}")
        original_tables = self.table_names()
        before = self.rows(("notes",))["notes"]
        self.assertEqual(index.delete([self.retired.stem]), 1)
        self.assertEqual(self.table_names(), original_tables)
        self.assertEqual(self.rows(("notes",))["notes"], [row for row in before if row[0] == self.kept.stem])

    def test_pure_delete_uses_stems_without_rebuilding_an_incompatible_format(self):
        self.build_full_index()
        db = index.db_path()
        with closing(sqlite3.connect(db)) as connection, connection:
            connection.execute("UPDATE meta SET value=? WHERE key='vec_format'", ("old-format-fixture",))
            metadata = connection.execute("SELECT key, value FROM meta ORDER BY key").fetchall()
        self.assertFalse(m.scale_index_ready())
        original_tables = self.table_names()
        before = self.rows(TABLES)
        expected = {table: [row for row in rows if row[0] == self.kept.stem] for table, rows in before.items()}
        self.assertTrue(m.sync_scale_index(delete=[self.retired.stem]))
        self.assertIn(self.retired.stem, m.load_embed_cache(), "SQL delete alone must not change the JSON cache")
        self.assertEqual(self.table_names(), original_tables)
        with closing(sqlite3.connect(db)) as connection:
            actual_metadata = connection.execute("SELECT key, value FROM meta ORDER BY key").fetchall()
        with self.subTest(surface="direct removal independent of vector format"):
            self.assertEqual(self.rows(TABLES), expected)
        with self.subTest(surface="preserve legacy format and metadata"):
            self.assertEqual(actual_metadata, metadata)

    def test_pure_delete_no_index_stays_a_no_create_success(self):
        self.assertTrue(m.sync_scale_index(delete=[self.retired.stem]))
        self.assertFalse(index.db_path().exists())


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(RetirementSQL)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(0 if result.wasSuccessful() and result.testsRun == 8 and not result.skipped else 1)
