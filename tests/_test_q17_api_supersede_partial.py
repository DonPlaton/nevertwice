"""A transient failed retirement must not turn into successful API capture."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import _env_guard  # noqa: F401,E402 - isolate before engine import
import _test_q13_sqlite_concurrency as fixtures  # noqa: E402
from _test_q13_sqlite_concurrency import api, m  # noqa: E402


class ApiSupersedePartial(unittest.TestCase):
    def test_transient_retirement_cache_failure_does_not_report_success(self):
        fixture = fixtures.SQLiteCacheConcurrency()
        fixture.setUp()
        self.addCleanup(fixture.tearDown)
        old_title = "elderberry service configuration"
        old = m.write_typed_note(m.TYPE_FOLDER["pattern"],
                                  {"title": old_title, "description": "old configuration"},
                                  "probe", "2000-01-01", [], "pattern")
        self.assertTrue(m.register_note_text([(old, "pattern", "probe", old_title, "old configuration", "")]))
        before = set((m.VAULT / "Patterns").glob("*.md"))
        original = m.save_embed_cache
        attempts = []
        def fail_once(*args, **kwargs):
            attempts.append(1)
            return False if len(attempts) == 1 else original(*args, **kwargs)
        with (patch.object(m, "save_embed_cache", side_effect=fail_once),
              patch.object(m, "git_autocommit")):
            with self.assertRaises(m.CacheWriteUnavailable) as raised:
                api.remember("elderberry updated configuration", project="probe",
                             description="new configuration", supersedes=old_title, embed=False)
        self.assertEqual(len(attempts), 1, "A later successful save must not conceal the first failure")
        self.assertRegex(str(raised.exception).lower(), r"search|index")
        self.assertTrue(list((m.VAULT / "Patterns" / "Superseded").glob(old + "*.md")))
        self.assertTrue(set((m.VAULT / "Patterns").glob("*.md")) - before,
                        "The replacement note already written must be preserved")
        self.assertFalse(m._lock_file().exists())
        self.assertEqual(fixtures.NETWORK_ATTEMPTS, [])


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(ApiSupersedePartial)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if result.wasSuccessful() and result.testsRun == 1 and not result.skipped else 1)
