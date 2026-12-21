"""A complete last journal record without a newline must not be discarded."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import _env_guard  # noqa: F401,E402 - isolate before engine import
import sandbox_guard  # noqa: E402
from nevertwice import memory_hook as m  # noqa: E402


class CompleteUnterminatedJournal(unittest.TestCase):
    def setUp(self):
        self.vault = Path(tempfile.mkdtemp(prefix="nw-q17-complete-tail-")).resolve()
        sandbox_guard.remove_at_exit(self.vault)
        m.PROJECTS_ROOT = self.vault / "transcripts"
        m.PROJECTS_ROOT.mkdir()
        m._rebase_vault(self.vault)
        sandbox_guard.verify_no_live_paths()
        m.EMBED_CACHE.write_text(json.dumps({"existing": {"desc": "snapshot"}}), encoding="utf8")
        self.header = json.dumps({"journal": 1, "base": m._snapshot_base()})

    def exercise(self, suffix, expected):
        journal = m._journal_path()
        journal.write_text(self.header + suffix, encoding="utf8")
        m._forget_memo()
        self.assertTrue(m.acquire_lock(timeout_s=3))
        try:
            loaded = m.load_embed_cache()
            self.assertTrue(expected <= loaded.keys())
            put = {"new": {"desc": "new acknowledged record"}}
            self.assertTrue(m.save_embed_cache({**loaded, **put}, put=put))
        finally:
            m.release_lock()
        m._forget_memo()
        cold = m.load_embed_cache()
        self.assertTrue((expected | {"new"}) <= cold.keys(), str(cold))
        self.assertFalse(m._lock_file().exists())

    def test_complete_header_without_newline_is_preserved(self):
        self.exercise("", {"existing"})

    def test_complete_record_without_newline_is_preserved(self):
        self.exercise("\n" + json.dumps({"put": "prior", "rec": {"desc": "previous"}}),
                      {"existing", "prior"})


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(CompleteUnterminatedJournal)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if result.wasSuccessful() and result.testsRun == 2 and not result.skipped else 1)
