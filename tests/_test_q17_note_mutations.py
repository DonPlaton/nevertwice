"""Note mutations must report incomplete cache or SQLite publication."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import _env_guard  # noqa: F401,E402 - isolate before engine import
import _test_q13_sqlite_concurrency as fixtures  # noqa: E402
from _test_q13_sqlite_concurrency import m  # noqa: E402


class NoteMutationPublication(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.SQLiteCacheConcurrency()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        self.assertTrue(m.acquire_lock(timeout_s=3))
        self.addCleanup(m.release_lock)

    def note(self, ntype, title):
        stem = m.write_typed_note(m.TYPE_FOLDER[ntype], {"title": title, "description": "probe"},
                                  "probe", "2000-01-01", [], ntype)
        self.assertTrue(m.register_note_text([(stem, ntype, "probe", title, "probe", "")]))
        path = m.VAULT / m.TYPE_FOLDER[ntype] / (stem + ".md")
        self.assertTrue(path.exists())
        return stem, path

    def attempt(self, operation, failure):
        ntype = "mistake" if operation == "resolve" else "pattern"
        stem, path = self.note(ntype, operation + " mutation probe")
        calls = {"archive": lambda: m.archive_old_typed(days=1),
                 "supersede": lambda: m.supersede_note(path, "replacement"),
                 "resolve": lambda: m.mark_resolved(path, "replacement")}
        target = {"cache": "save_embed_cache", "sqlite": "sync_scale_index",
                  "read": "load_embed_cache"}[failure]
        fault = ({"side_effect": m.CacheReadUnavailable("synthetic read failure")} if failure == "read"
                 else {"return_value": False})
        with patch.object(m, target, **fault) as rejected:
            with self.assertRaises(m.CacheWriteUnavailable) as raised:
                calls[operation]()
        rejected.assert_called_once()
        self.assertRegex(str(raised.exception).lower(), r"search|index|cache")
        if failure == "cache":
            self.assertIsNone(m._EMBED_CACHE_MEMO["data"], "A failed save must discard the mutated memo")
        if operation == "archive":
            self.assertFalse(path.exists())
            self.assertTrue(list((path.parent / "Archive").glob(stem + "*.md")))
        elif operation == "supersede":
            self.assertFalse(path.exists())
            self.assertTrue(list((path.parent / "Superseded").glob(stem + "*.md")))
        else:
            self.assertEqual(m._read_frontmatter_file(path).get("status"), "resolved")
        self.assertEqual(fixtures.NETWORK_ATTEMPTS, [])

    def test_archive_cache_failure(self):
        self.attempt("archive", "cache")

    def test_archive_sqlite_failure(self):
        self.attempt("archive", "sqlite")

    def test_archive_cache_read_failure(self):
        self.attempt("archive", "read")

    def test_supersede_cache_failure(self):
        self.attempt("supersede", "cache")

    def test_supersede_sqlite_failure(self):
        self.attempt("supersede", "sqlite")

    def test_supersede_cache_read_failure(self):
        self.attempt("supersede", "read")

    def test_resolve_cache_failure(self):
        self.attempt("resolve", "cache")

    def test_resolve_sqlite_failure(self):
        self.attempt("resolve", "sqlite")

    def test_resolve_cache_read_failure(self):
        self.attempt("resolve", "read")

    def test_supersede_with_deferred_cache_reports_sqlite_failure(self):
        stem, path = self.note("pattern", "deferred mutation probe")
        cache = m.load_embed_cache()
        with patch.object(m, "sync_scale_index", return_value=False) as rejected:
            with self.assertRaises(m.CacheWriteUnavailable):
                m.supersede_note(path, "replacement", cache=cache)
        rejected.assert_called_once()
        self.assertNotIn(stem, cache)
        self.assertTrue(list((path.parent / "Superseded").glob(stem + "*.md")))
        self.assertEqual(fixtures.NETWORK_ATTEMPTS, [])


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(NoteMutationPublication)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if result.wasSuccessful() and result.testsRun == 10 and not result.skipped else 1)
