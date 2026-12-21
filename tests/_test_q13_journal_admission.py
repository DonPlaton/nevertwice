"""Q13: a locked writer must not acknowledge unreplayable journal records."""
from __future__ import annotations

from datetime import datetime
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(HERE), str(ROOT)]
import _env_guard  # noqa: F401,E402 - isolate before importing the engine
import sandbox_guard  # noqa: E402


def deny_network(event, args):
    if event.startswith("socket."):
        raise AssertionError("Journal acceptance attempted network access")


sys.addaudithook(deny_network)
from nevertwice import memory_hook as m  # noqa: E402


class JournalAdmission(unittest.TestCase):
    def setUp(self):
        self.vault = Path(tempfile.mkdtemp(prefix="nw-q13-admission-")).resolve()
        sandbox_guard.remove_at_exit(self.vault)
        m.PROJECTS_ROOT = self.vault / "transcripts"
        m.PROJECTS_ROOT.mkdir()
        m._rebase_vault(self.vault)
        sandbox_guard.verify_no_live_paths()
        self.original = {"existing": {"project": "review", "desc": "original"}}
        m.EMBED_CACHE.write_text(json.dumps(self.original), encoding="utf-8")
        self.journal = m._journal_path()

    def test_version_admission_matches_reader_and_writer_preserves_foreign_bytes(self):
        for label, version, supported in (("one", 1, True), ("true", True, True),
                                           ("float_one", 1.0, True), ("two", 2, False),
                                           ("false", False, False), ("string", "1", False),
                                           ("missing", None, False)):
            with self.subTest(version=label):
                if self.journal.exists():
                    self.journal.unlink()
                for path in self.vault.glob(self.journal.name + ".stale-*"):
                    path.unlink()
                m.EMBED_CACHE.write_text(json.dumps(self.original), encoding="utf-8")
                header = {"base": m._snapshot_base()}
                if label != "missing":
                    header["journal"] = version
                raw = (json.dumps(header) + "\n" + json.dumps({
                    "put": "earlier", "rec": {"project": "review", "desc": "prior"}
                }) + "\n").encode("utf-8")
                self.journal.write_bytes(raw)
                m._forget_memo()
                self.assertTrue(m.acquire_lock(timeout_s=3))
                try:
                    loaded = m.load_embed_cache()
                    self.assertEqual(self.journal.read_bytes(), raw)
                    self.assertEqual("earlier" in loaded, supported)
                    put = {"acknowledged": {"project": "review", "desc": "new"}}
                    saved = m.save_embed_cache({**loaded, **put}, put=put)
                    self.assertEqual(saved, supported)
                    if not supported:
                        self.assertEqual(self.journal.read_bytes(), raw)
                        self.assertEqual(json.loads(m.EMBED_CACHE.read_text(encoding="utf-8")), self.original)
                        self.assertFalse(m.save_embed_cache({**m.load_embed_cache(), **put}))
                        self.assertEqual(self.journal.read_bytes(), raw)
                finally:
                    m.release_lock()
                m._forget_memo()
                cold = m.load_embed_cache()
                self.assertEqual("acknowledged" in cold, supported,
                                 "Only an acknowledged write may become visible")
                self.assertEqual("earlier" in cold, supported)
                archived = list(self.vault.glob(self.journal.name + ".stale-*"))
                self.assertEqual(archived, [])
                if not supported:
                    self.assertEqual(self.journal.read_bytes(), raw)

    def test_failed_quarantine_refuses_write_and_preserves_both_files(self):
        original = m.EMBED_CACHE.read_bytes()
        foreign = b'{"journal":1,"base":{"size":123,"mtime_ns":1,"ends":"foreign"}}\n'
        foreign += b'{"put":"foreign","rec":{"desc":"preserve this journal"}}\n'
        self.journal.write_bytes(foreign)
        real_replace = m.os.replace
        blocked = []

        def reject_journal_move(src, dst):
            if Path(src) == self.journal:
                blocked.append(Path(dst))
                raise PermissionError("synthetic quarantine failure")
            return real_replace(src, dst)

        self.assertTrue(m.acquire_lock(timeout_s=3))
        try:
            loaded = m.load_embed_cache()
            self.assertEqual(loaded, self.original)
            self.assertEqual(self.journal.read_bytes(), foreign)
            put = {"new": {"project": "review", "desc": "pending"}}
            with patch.object(m.os, "replace", side_effect=reject_journal_move):
                self.assertFalse(m.save_embed_cache({**loaded, **put}, put=put))
            self.assertEqual(blocked, [], "The writer must not attempt to move the journal")
            self.assertEqual(m.EMBED_CACHE.read_bytes(), original)
            self.assertEqual(self.journal.read_bytes(), foreign)
            self.assertIsNone(m._EMBED_CACHE_MEMO["data"])
        finally:
            m.release_lock()
        self.assertFalse(m._lock_file().exists())

    def test_repeated_writes_preserve_the_foreign_journal(self):
        class FixedDatetime(datetime):
            @classmethod
            def now(cls, tz=None):
                return cls(2026, 11, 13, 12, 34, 56, tzinfo=tz)

        foreign = (json.dumps({"journal": 1, "base": {"size": 1}}) + "\n"
                   + json.dumps({"put": "foreign-1", "rec": {"desc": "foreign"}})
                   + "\n").encode("utf-8")
        self.journal.write_bytes(foreign)
        snapshot = m.EMBED_CACHE.read_bytes()
        with patch.object(m, "datetime", FixedDatetime):
            for number in (1, 2):
                m._forget_memo()
                self.assertTrue(m.acquire_lock(timeout_s=3))
                try:
                    loaded = m.load_embed_cache()
                    self.assertEqual(self.journal.read_bytes(), foreign)
                    put = {f"new-{number}": {"project": "review", "desc": "acknowledged"}}
                    self.assertFalse(m.save_embed_cache({**loaded, **put}, put=put))
                    self.assertEqual(self.journal.read_bytes(), foreign)
                    self.assertEqual(m.EMBED_CACHE.read_bytes(), snapshot)
                finally:
                    m.release_lock()
        archived = list(self.vault.glob(self.journal.name + ".stale-*"))
        self.assertEqual(archived, [], "Repeated refusals must not move the journal")
        m._forget_memo()
        self.assertFalse({"new-1", "new-2"} & m.load_embed_cache().keys())


if __name__ == "__main__":
    result = unittest.main(verbosity=2, exit=False).result
    sys.exit(0 if result.wasSuccessful() and result.testsRun == 3 and not result.skipped else 1)
