"""A failed fallback embed cannot advance the write-side dedup state."""

from copy import deepcopy
from pathlib import Path
import sys
from unittest import TestCase, TestLoader, TextTestRunner
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
ROOT = next(path for path in HERE.parents if (path / "tests/_env_guard.py").is_file())
sys.path[:0] = [str(ROOT / "tests"), str(ROOT)]
import _env_guard  # noqa: F401,E402 - isolate the engine path before importing fixtures
import _test_write_dedup_vector_reuse as accepted  # noqa: E402


class FailedProvider(TestCase):
    def setUp(self):
        fixture = accepted.WriteDedupReuse()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.fixture = fixture

    def test_failed_embedding_leaves_pending_and_memo_until_a_successful_query(self):
        fixture = self.fixture
        engine = accepted.engine
        target = fixture.seed_target()
        old_stamp = engine._embed_cache_sig()
        old_cache = deepcopy(engine.load_embed_cache())

        peer, peer_record = fixture.peer("now-published", title="Independent published note", vec=accepted.FRESH)
        legacy_target = dict(target)
        del legacy_target["embedding_input_sha256"]
        fixture.publish_cache({accepted.STEM: legacy_target, peer.stem: peer_record})
        new_stamp = engine._embed_cache_sig()
        self.assertNotEqual(new_stamp, old_stamp)
        peer_bytes = peer.read_bytes()

        fixture.cold()
        engine._NDUP_MEMO[:] = [old_stamp, old_cache]
        engine._NDUP_PENDING[:] = [deepcopy(peer_record)]
        fixture.provider.respond = False
        with self.subTest(stage="unavailable"):
            self.assertEqual(fixture.write(), accepted.STEM)
            self.assertEqual(len(fixture.requests), 1)
            self.assertIsNone(engine._NDUP_LAST_VEC[0])
            self.assertEqual(engine._NDUP_PENDING, [peer_record])
            self.assertEqual(engine._NDUP_MEMO[0], old_stamp)
            self.assertIs(engine._NDUP_MEMO[1], old_cache)
            self.assertEqual(peer.read_bytes(), peer_bytes)

        fixture.requests.clear()
        fixture.provider.respond = True
        fixture.provider.vector = accepted.FRESH
        with self.subTest(stage="recovered"):
            self.assertEqual(fixture.write(), accepted.STEM)
            self.assertEqual(len(fixture.requests), 1)
            self.assertEqual(engine._NDUP_MEMO[0], new_stamp)
            self.assertEqual(set(engine._NDUP_MEMO[1]), {accepted.STEM, peer.stem})
            self.assertEqual(len(engine._NDUP_PENDING), 1)
            self.assertEqual((engine._NDUP_PENDING[0]["stem"], engine._NDUP_PENDING[0]["vec"]),
                             (accepted.STEM, accepted.FRESH))
            self.assertIsNone(engine._NDUP_LAST_VEC[0])
            self.assertEqual(peer.read_bytes(), peer_bytes)

    def test_first_capture_can_recover_after_one_transient_transport_failure(self):
        fixture = self.fixture
        engine = accepted.engine
        seen = []

        def transport(url, payload, headers, timeout):
            seen.append(payload["input"])
            return None if len(seen) == 1 else {"embeddings": [accepted.PERSISTED]}

        self.assertIsNone(engine._embed_cache_sig())
        with patch.object(engine, "_embed_http", side_effect=transport):
            self.assertTrue(fixture.capture()["stored"])
        self.assertIn(accepted.SID, engine.load_processed())
        self.assertEqual(seen, [accepted.INPUT, accepted.INPUT])
        self.assertEqual(engine.load_embed_cache()[accepted.STEM]["vec"], accepted.PERSISTED)

    def test_read_failure_still_makes_the_old_embedding_attempt_and_returns_no_candidates(self):
        fixture = self.fixture
        engine = accepted.engine
        fixture.seed_target()
        fixture.cold()
        with (patch.object(engine, "load_embed_cache", side_effect=engine.CacheReadUnavailable("fixture read failure")),
              patch.object(engine, "log", wraps=engine.log) as log,
              fixture.lease()):
            candidates = engine._near_duplicate_paths(fixture.folder, accepted.PROJECT, "decision", accepted.TITLE,
                                                       accepted.DESCRIPTION, accepted.PREVENTION, {accepted.STEM})
        self.assertEqual(candidates, [])
        self.assertIsNone(engine._NDUP_LAST_VEC[0])
        self.assertTrue(any("near-dup gate skipped (CacheReadUnavailable: fixture read failure)" in call.args[0]
                            for call in log.call_args_list))
        self.assertEqual(len(fixture.requests), 1)

    def test_complete_current_cache_cannot_certify_a_different_memo_object_for_reuse(self):
        fixture = self.fixture
        engine = accepted.engine
        target = fixture.seed_target()
        stale = deepcopy(engine.load_embed_cache())
        legacy_target = dict(target)
        del legacy_target["embedding_input_sha256"]
        fixture.publish_cache({accepted.STEM: legacy_target})
        current_stamp = engine._embed_cache_sig()
        fixture.cold()
        # A failed prior cache load can leave the old object stamped with a new
        # filesystem signature. A healthy primary must not vouch for that object.
        engine._NDUP_MEMO[:] = [current_stamp, stale]
        fixture.provider.vector = accepted.FRESH
        self.assertEqual(fixture.write(), accepted.STEM)
        self.assertNotIn("embedding_input_sha256", engine.load_embed_cache()[accepted.STEM])
        self.assertTrue(engine._cache_generation_safe())
        self.assertEqual(len(fixture.requests), 1)
        self.assertEqual(engine._NDUP_PENDING[-1]["vec"], accepted.FRESH)


if __name__ == "__main__":
    sys.addaudithook(accepted.blocked_socket)
    result = TextTestRunner(verbosity=2).run(TestLoader().loadTestsFromTestCase(FailedProvider))
    raise SystemExit(0 if result.testsRun == 4 and result.wasSuccessful() and not result.skipped else 1)
