"""A snapshot reader rejects data/schema mutation and never creates a missing DB."""
from contextlib import closing
from hashlib import sha256
from pathlib import Path
import sqlite3
import sys
import unittest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(HERE), str(ROOT)]
import _env_guard  # noqa: F401,E402
from _sandbox import make_sandbox  # noqa: E402
from nevertwice import memory_hook as m, index_sqlite as index  # noqa: E402


class ReaderWrites(unittest.TestCase):
    def setUp(self):
        self.vault = make_sandbox(m, "a181_reader_write_", offline=True)

    def test_opened_reader_rejects_data_and_schema_writes(self):
        with closing(index._connect()) as writer:
            writer.execute("CREATE TABLE payload (value TEXT)")
            writer.execute("INSERT INTO payload VALUES ('preserved')")
            writer.commit()
        before = sha256(index.db_path().read_bytes()).hexdigest()
        # Connector keyword is an explicit prototype API, not a production setting.
        with closing(index._connect(query_only=True)) as reader:
            self.assertEqual(reader.execute("PRAGMA query_only").fetchone(), (1,))
            self.assertEqual(reader.execute("SELECT value FROM payload").fetchall(), [("preserved",)])
            for statement in ("INSERT INTO payload VALUES ('changed')", "UPDATE payload SET value='changed'",
                              "DELETE FROM payload", "CREATE TABLE forbidden (id)", "DROP TABLE payload"):
                with self.subTest(statement=statement), self.assertRaises(sqlite3.OperationalError):
                    reader.execute(statement)
        self.assertEqual(sha256(index.db_path().read_bytes()).hexdigest(), before)
        self.assertFalse(index.db_path().with_name(index.db_path().name + "-wal").exists())

    def test_reader_open_missing_database_never_creates_it(self):
        self.assertFalse(index.db_path().exists())
        with self.assertRaises(sqlite3.OperationalError):
            index._connect(query_only=True)
        self.assertFalse(index.db_path().exists())


if __name__ == "__main__":
    result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(ReaderWrites))
    raise SystemExit(0 if result.wasSuccessful() and result.testsRun == 2 and not result.skipped else 1)
