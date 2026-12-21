"""SQLite integration of the proposed packed-scope snapshot boundary."""
from contextlib import closing
from hashlib import sha256
from pathlib import Path
import re
import sqlite3
import struct
import sys
import threading
import unittest
from unittest.mock import patch

ROOT = next(parent for parent in Path(__file__).resolve().parents
            if (parent / "tests" / "_env_guard.py").is_file())
sys.path[:0] = [str(ROOT / "tests"), str(ROOT)]
import _env_guard  # noqa: F401,E402
from _sandbox import make_sandbox  # noqa: E402
from nevertwice import index_sqlite as index, memory_hook as m  # noqa: E402


PROJECT = "historyworkshop"
FOREIGN = "otherworkshop"
ABSENT = "emptyworkshop"
COLUMNS = ("stem", "project", "ntype", "title", "descr", "prevention",
           "recurrence", "resolved", "confidence", "salience", "vec")
OLD_META = {"model": "ollama:old-fixture", "vec_format": "e",
            "lex_format": "raw", "dim": "4", "generation_marker": "before-writer"}
NEW_META = {"model": "ollama:new-fixture", "vec_format": "b1",
            "lex_format": "morph1", "dim": "4", "generation_marker": "after-writer"}
FOREIGN_ROW = ("foreign", FOREIGN, "pattern", "Foreign title", "Foreign body",
               "", 1, 0, None, 0.0, b"")
OLD_ROWS = [
    ("z-old", PROJECT, "pattern", "Old keeper", "Amber old marker", "",
     3, 0, 0.75, 0.125, struct.pack("<4e", 1.0, -0.5, 0.5, 0.0)),
    ("b-old", PROJECT, "mistake", "Old redirect", "Beryl old marker", "Retain old prevention",
     2, 1, None, 0.0, b""),
]
NEW_ROWS = [
    ("z-old", PROJECT, "pattern", "New keeper", "Cedar new marker", "",
     7, 0, 0.875, 0.25, b"\x04\x00\x05"),
    ("c-new", PROJECT, "decision", "New addition", "Drift new marker", "",
     1, 0, None, 0.0, b"\x04\x00\x0a"),
    ("a-new", PROJECT, "mistake", "New resolution", "Elm new marker", "Retain new prevention",
     4, 1, 0.5, 0.375, b"\x04\x00\x0f"),
]


class PackedSnapshot(unittest.TestCase):
    def setUp(self):
        self.vault = make_sandbox(m, "a181_snapshot_", offline=True)
        self.db = self.vault / ".index.sqlite"
        self.connect = index._connect
        for owner, name in ((index, "_unpack"), (m, "embed_text"),
                            (m, "embedder_available"), (m, "generate_json")):
            forbidden = patch.object(owner, name, side_effect=AssertionError(f"unexpected {name}"))
            forbidden.start()
            self.addCleanup(forbidden.stop)

    def write_generation(self, con, meta, scoped):
        con.execute("BEGIN IMMEDIATE")
        con.execute("DELETE FROM meta")
        con.executemany("INSERT INTO meta(key, value) VALUES (?, ?)", meta.items())
        con.execute("DELETE FROM notes")
        fields = ",".join(COLUMNS)
        markers = ",".join("?" for _ in COLUMNS)
        con.executemany(f"INSERT INTO notes ({fields}) VALUES ({markers})",
                        [scoped[0], FOREIGN_ROW, *scoped[1:]])
        con.commit()

    def seed(self):
        with closing(self.connect()) as con:
            self.assertEqual(con.execute("PRAGMA journal_mode").fetchone(), ("wal",))
            fts = index._create_schema(con)
            con.commit()
            self.write_generation(con, OLD_META, OLD_ROWS)
            if fts:
                self.assertEqual(con.execute("SELECT COUNT(*) FROM notes_fts").fetchone(), (0,))
            selected = con.execute(f"SELECT {','.join(COLUMNS)} FROM notes WHERE project = ?",
                                   (PROJECT,)).fetchall()
        self.assertEqual(selected, OLD_ROWS, "fixture must retain its deliberately non-sorted SQL order")

    def assert_closed(self, connections, *, count=1):
        self.assertEqual(len(connections), count)
        for connection in connections:
            with self.assertRaisesRegex(sqlite3.ProgrammingError, "closed"):
                connection.execute("SELECT 1")

    def assert_snapshot(self, result, expected_meta, expected_rows):
        self.assertIsInstance(result, tuple)
        metadata, rows = result
        self.assertIsInstance(metadata, dict)
        self.assertEqual(metadata, expected_meta)
        rows = list(rows)
        self.assertEqual(rows, expected_rows)
        for row in rows:
            self.assertIs(type(row), tuple)
            self.assertIs(type(row[-1]), bytes)

    def test_wal_commit_between_meta_and_rows_never_mixes_generations(self):
        self.seed()
        at_rows, writer_finished = threading.Event(), threading.Event()
        writer_faults, barrier_faults, phases, reader_connections = [], [], [], []

        def writer():
            try:
                if not at_rows.wait(5):
                    raise AssertionError("reader never reached the row SELECT")
                with closing(self.connect()) as con:
                    self.write_generation(con, NEW_META, NEW_ROWS)
            except Exception as error:
                writer_faults.append(error)
            finally:
                writer_finished.set()

        def observe_connection(*args, **kwargs):
            con = self.connect(*args, **kwargs)
            reader_connections.append(con)

            def trace(sql):
                if not sql.lstrip().upper().startswith("SELECT"):
                    return
                if re.search(r"\bFROM\s+meta\b", sql, re.I):
                    phases.append(("meta", con.in_transaction))
                elif re.search(r"\bFROM\s+notes\b", sql, re.I):
                    phases.append(("rows", con.in_transaction))
                    at_rows.set()
                    if not writer_finished.wait(5):
                        barrier_faults.append("writer did not commit while the reader waited")

            con.set_trace_callback(trace)
            return con

        worker = threading.Thread(target=writer, name="a181-fixture-writer", daemon=True)
        worker.start()
        try:
            with patch.object(index, "_connect", side_effect=observe_connection):
                earlier = index.read_packed_scope(PROJECT)
        finally:
            worker.join(timeout=7)
        self.assertFalse(worker.is_alive(), "fixture writer did not terminate")
        self.assertEqual(writer_faults, [])
        self.assertEqual(barrier_faults, [])
        self.assertEqual(phases, [("meta", True), ("rows", True)])
        self.assert_closed(reader_connections)
        self.assert_snapshot(earlier, OLD_META, OLD_ROWS)
        self.assert_snapshot(index.read_packed_scope(PROJECT), NEW_META, NEW_ROWS)

    def test_mid_cursor_sqlite_error_escapes_and_closes_owned_connection(self):
        self.seed()
        reader_connections = []
        fetched = []

        def observe_connection(*args, **kwargs):
            con = self.connect(*args, **kwargs)
            reader_connections.append(con)

            def row_factory(cursor, row):
                if tuple(field[0] for field in cursor.description) == COLUMNS:
                    fetched.append(row[0])
                    if len(fetched) == 2:
                        raise sqlite3.OperationalError("fixture read failed after one row")
                return row

            con.row_factory = row_factory
            return con

        with patch.object(index, "_connect", side_effect=observe_connection):
            with self.assertRaisesRegex(sqlite3.OperationalError, "fixture read failed after one row"):
                index.read_packed_scope(PROJECT)
        self.assertEqual(fetched, [row[0] for row in OLD_ROWS])
        self.assert_closed(reader_connections)
        self.assert_snapshot(index.read_packed_scope(PROJECT), OLD_META, OLD_ROWS)

    def test_full_project_and_empty_scope_preserve_raw_shape_and_do_not_mutate_db(self):
        self.seed()
        original = sha256(self.db.read_bytes()).hexdigest()
        connections = []

        def observe_connection(*args, **kwargs):
            con = self.connect(*args, **kwargs)
            connections.append(con)
            return con

        with patch.object(m, "RETRIEVAL_PREFILTER_LIMIT", 1), \
                patch.object(index, "_connect", side_effect=observe_connection):
            self.assert_snapshot(index.read_packed_scope(PROJECT), OLD_META, OLD_ROWS)
            self.assert_snapshot(index.read_packed_scope(FOREIGN), OLD_META, [FOREIGN_ROW])
            self.assert_snapshot(index.read_packed_scope(ABSENT), OLD_META, [])
        self.assert_closed(connections, count=3)
        self.assertEqual(sha256(self.db.read_bytes()).hexdigest(), original)

    def test_missing_db_returns_none_and_remains_missing(self):
        self.assertFalse(self.db.exists())
        self.assertIsNone(index.read_packed_scope(PROJECT))
        self.assertFalse(self.db.exists())

    def test_database_moved_before_reader_open_is_not_recreated(self):
        self.seed()
        self.assertEqual(self.db, index.db_path())
        self.assertEqual(self.db.parent, self.vault)
        self.assertTrue(self.vault.name.startswith("a181_snapshot_"))
        backup = self.db.with_name(".index.before-reader-open.sqlite")
        self.assertFalse(backup.exists())
        expected = sha256(self.db.read_bytes()).hexdigest()
        moves = []

        def move_before_connect(*args, **kwargs):
            self.db.replace(backup)
            moves.append(backup)
            return self.connect(*args, **kwargs)

        with patch.object(index, "_connect", side_effect=move_before_connect):
            with self.assertRaises(sqlite3.OperationalError) as failed_open:
                index.read_packed_scope(PROJECT)
        self.assertEqual(moves, [backup])
        self.assertEqual(sha256(backup.read_bytes()).hexdigest(), expected)
        self.assertFalse(self.db.exists(), f"reader recreated the moved database: {failed_open.exception}")


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(PackedSnapshot)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(0 if result.wasSuccessful() and result.testsRun == 5 and not result.skipped else 1)
