"""SQLite readers interpret user-supplied filenames as literal paths."""
from contextlib import closing
from hashlib import sha256
import os
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory, gettempdir
import unittest

ROOT = next(parent for parent in Path(__file__).resolve().parents
            if (parent / "tests" / "_env_guard.py").is_file())
sys.path[:0] = [str(ROOT / "tests"), str(ROOT)]
import _env_guard  # noqa: F401,E402 - isolate before product imports
from nevertwice import migrate, store_version  # noqa: E402


PAYLOAD = (7, "Folio α", "The keyed record has a literal # and 100% confidence.",
           "decision", "fixture-author", "2026-01-02T12:34:56Z")
DECOY = (99, "Decoy folio", "This record is from the wrong SQLite file.",
         "pattern", "other-author", "2025-02-03T10:00:00Z")
EXPECTED_EXPORT = [{
    "type": "decision",
    "title": "Folio α",
    "description": "The keyed record has a literal # and 100% confidence.",
    "prevention": "",
    "source": "claude-mem",
    "author": "fixture-author",
    "created": "2026-01-02",
    "ref": "observations#7",
}]


class SQLiteUriPaths(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix="nevertwice-sqlite-uri-")
        self.folder = Path(temp.name).resolve()
        self.assertTrue(self.folder.is_relative_to(Path(gettempdir()).resolve()))
        self.addCleanup(temp.cleanup)
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(self.folder)

    def write_database(self, path, row=PAYLOAD):
        absolute = Path(path).resolve()
        self.assertTrue(absolute.is_relative_to(self.folder))
        absolute.parent.mkdir(parents=True, exist_ok=True)
        # The fixture writer uses an ordinary filesystem path, never a SQLite URI.
        with closing(sqlite3.connect(absolute)) as writer:
            writer.execute("CREATE TABLE observations("
                           "id INTEGER PRIMARY KEY, title TEXT, content TEXT, "
                           "type TEXT, author TEXT, created_at TEXT)")
            writer.execute("INSERT INTO observations VALUES (?, ?, ?, ?, ?, ?)", row)
            writer.commit()

    def file_inventory(self):
        return {file.relative_to(self.folder): sha256(file.read_bytes()).hexdigest()
                for file in self.folder.rglob("*") if file.is_file()}

    def path_matrix(self):
        for name in ("ordinary-absolute.sqlite", "folder # fragment/index.sqlite",
                     "literal%23escape.sqlite", "витрина café/notes with spaces.sqlite"):
            path = self.folder / name
            self.write_database(path)
            yield "absolute", path
            yield "relative", path.relative_to(self.folder)

    def verify_unchanged_read(self, reader, path):
        before = self.file_inventory()
        try:
            return reader(path)
        finally:
            self.assertEqual(self.file_inventory(), before, f"reading {path} changed the fixture files")

    def test_digest_is_identical_at_literal_absolute_and_relative_paths(self):
        ordinary = Path("reference.sqlite")
        self.write_database(ordinary)
        expected = self.verify_unchanged_read(store_version.content_digest, ordinary)
        self.assertRegex(expected, r"\A[0-9a-f]{16}\Z")
        for form, path in self.path_matrix():
            with self.subTest(form=form, path=path):
                self.assertEqual(self.verify_unchanged_read(store_version.content_digest, path), expected)

    def test_export_preserves_exact_record_and_provenance_at_literal_paths(self):
        for form, path in self.path_matrix():
            with self.subTest(form=form, path=path):
                actual = self.verify_unchanged_read(migrate.parse_claude_mem, path)
                self.assertEqual(actual, EXPECTED_EXPORT)

    def test_uri_looking_names_cannot_select_or_create_a_sibling_database(self):
        reference = Path("reference.sqlite")
        self.write_database(reference)
        digest = self.verify_unchanged_read(store_version.content_digest, reference)
        self.assertRegex(digest, r"\A[0-9a-f]{16}\Z")
        for name, reader, expected in (
            ("digest", store_version.content_digest, digest),
            ("export", migrate.parse_claude_mem, EXPECTED_EXPORT),
        ):
            collisions = (("fragment", "observations.sqlite#mode=memory&cache=shared", "observations.sqlite", True),
                          ("escape", "literal%2Eexport.sqlite", "literal.export.sqlite", True),
                          ("missing-prefix", "not-a-sibling.sqlite#mode=rwc", "not-a-sibling.sqlite", False))
            for case, filename, sibling, exists in collisions:
                with self.subTest(reader=name, case=case):
                    parent = Path(name) / case
                    target, other = parent / filename, parent / sibling
                    self.write_database(target)
                    if exists:
                        self.write_database(other, DECOY)
                        self.assertNotEqual(reader(other), expected, "decoy must give a distinct result")
                    self.assertEqual(other.exists(), exists)
                    self.assertEqual(self.verify_unchanged_read(reader, target), expected)

    def test_missing_paths_preserve_return_values_and_never_create_a_database(self):
        for path in (Path("missing.sqlite"), Path("literal%23missing.sqlite"),
                     Path("missing-prefix.sqlite#mode=rwc")):
            with self.subTest(path=path, reader="digest"):
                self.assertIsNone(self.verify_unchanged_read(store_version.content_digest, path))
            with self.subTest(path=path, reader="export"):
                self.assertEqual(self.verify_unchanged_read(migrate.parse_claude_mem, path), [])

    def test_existing_corrupt_file_keeps_previous_unreadable_behavior(self):
        ordinary = Path("corrupt.sqlite")
        literal = Path("corrupt%23literal.sqlite")
        for path in (ordinary, literal):
            path.write_bytes(b"A fixture file with no SQLite header.")
        baseline = self.verify_unchanged_read(store_version.content_digest, ordinary)
        self.assertRegex(baseline, r"\Aunreadable: \w+")
        with self.assertRaises(sqlite3.DatabaseError) as ordinary_error:
            self.verify_unchanged_read(migrate.parse_claude_mem, ordinary)
        with self.subTest(reader="digest"):
            self.assertEqual(self.verify_unchanged_read(store_version.content_digest, literal), baseline)
        with self.subTest(reader="export"):
            with self.assertRaises(sqlite3.DatabaseError) as literal_error:
                self.verify_unchanged_read(migrate.parse_claude_mem, literal)
            self.assertIs(type(literal_error.exception), type(ordinary_error.exception))


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(SQLiteUriPaths)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(0 if result.wasSuccessful() and result.testsRun == 5 and not result.skipped else 1)
