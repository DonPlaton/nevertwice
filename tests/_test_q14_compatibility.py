"""Catch publication of a failed writer's memo and preserve zero-argument cache readers."""
from contextlib import closing
from pathlib import Path
from queue import Queue
import sys
from threading import Event, Thread
import unittest
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
PACKAGE_ROOT = HERE.parent
sys.path[:0] = [str(HERE), str(PACKAGE_ROOT)]
import _env_guard  # noqa: F401,E402 - isolate before engine import
import _test_q13_sqlite_concurrency as fixtures  # noqa: E402
from _test_q13_sqlite_concurrency import index, indexed_descriptions, m  # noqa: E402


class BuildPublicationCompatibility(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.SQLiteCacheConcurrency()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)

    def test_zero_argument_source_can_supply_rows_without_cache_files(self):
        m.EMBED_CACHE.unlink()
        m.EMBED_CACHE.with_name(m.EMBED_CACHE.name + ".bak").unlink(missing_ok=True)
        m._journal_path().unlink()
        m._forget_memo()
        row = {"project": fixtures.PROJECT, "ntype": "pattern",
               "title": "Moss configuration", "desc": "Moss configuration comes from the source.",
               "vec": [0.25, -0.5]}
        with patch.object(m, "load_embed_cache", lambda: {"in-memory-moss": row}):
            try:
                count = index.build()
            except TypeError as error:
                self.fail(f"The zero-argument cache source could not supply rows: {error}")
            self.assertEqual(count, 1)
        self.assertEqual(indexed_descriptions(), {"in-memory-moss": row["desc"]})
        self.assertFalse(m.EMBED_CACHE.exists())
        self.assertFalse(m.EMBED_CACHE.with_name(m.EMBED_CACHE.name + ".bak").exists())
        self.assertFalse(m._journal_path().exists())

    def test_stale_format_rebuild_reaches_markdown_error_and_falls_back(self):
        with closing(index._connect()) as con, con:
            con.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('vec_format', 'ancient')")
        markdown_reads = []

        def unavailable_markdown():
            markdown_reads.append(True)
            raise OSError("Synthetic Markdown read failure")

        with (
            patch.object(m, "load_embed_cache", lambda *args, **kwargs: {"a-note": [0.0, 1.0]}),
            patch.object(m, "_iter_all_notes", unavailable_markdown),
        ):
            hits, mode = index.search("cedarledger", fixtures.PROJECT)
        self.assertEqual(markdown_reads, [True], "Migration never reached the required Markdown read")
        self.assertTrue(mode.startswith("lexical"), mode)
        self.assertEqual([hit["description"] for hit in hits if "cedarledger" in hit["description"]],
                         ["The cedarledger configuration is recorded in the recovery runbook."])
        self.assertEqual(index.index_meta()["vec_format"], "ancient")
        self.assertEqual(indexed_descriptions(), self.fixture.rows)

    def test_failed_same_process_save_cannot_publish_an_uncommitted_memo_edit(self):
        before = (m.EMBED_CACHE.read_bytes(), m._journal_path().read_bytes())
        initial = indexed_descriptions()
        admitted, writer_done = Event(), Event()
        writers = Queue()
        actual_load = m.load_embed_cache
        waits = []
        stem = next(stem for stem, desc in initial.items() if "cedarledger" in desc)
        mutated = "Uncommitted edit in the borrowed cache."

        def read_at_cut(*args, **kwargs):
            cache = actual_load(*args, **kwargs)
            if not waits:
                waits.append(True)
                admitted.set()
                if not writer_done.wait(10):
                    raise AssertionError("The writer did not return at the admission cut")
            return cache

        def fail_append(*args, **kwargs):
            raise PermissionError("Synthetic append failure before touching the journal")

        def writer():
            try:
                if not admitted.wait(10) or not m.acquire_lock(timeout_s=3):
                    raise AssertionError("The writer did not obtain its lease")
                try:
                    cache = actual_load()
                    cache[stem]["desc"] = mutated
                    writers.put(m.save_embed_cache(cache, put={stem: cache[stem]}))
                finally:
                    m.release_lock()
            except BaseException as error:
                writers.put(error)
            finally:
                writer_done.set()

        thread = Thread(target=writer)
        with (
            patch.object(m, "load_embed_cache", read_at_cut),
            patch.object(m, "_journal_append", fail_append),
        ):
            thread.start()
            try:
                try:
                    count = index.build()
                except m.CacheReadUnavailable:
                    count = None
            finally:
                admitted.set()
                thread.join(12)
        self.assertFalse(thread.is_alive(), "Fixture writer did not exit")
        self.assertIs(writers.get(timeout=2), False, "Fixture writer did not encounter the injected append failure")
        self.assertEqual(waits, [True])
        self.assertEqual((m.EMBED_CACHE.read_bytes(), m._journal_path().read_bytes()), before)
        self.assertEqual({key: value["desc"] for key, value in actual_load().items()}, initial)
        self.assertEqual(indexed_descriptions(), initial, "SQLite published a write the cache rejected")
        if count is not None:
            self.assertEqual(count, len(initial))
        self.assertFalse(m._lock_file().exists())


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(BuildPublicationCompatibility)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if result.wasSuccessful() and result.testsRun == 3 and not result.skipped else 1)
