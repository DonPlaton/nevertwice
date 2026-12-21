"""Preserve privacy-veto and cache-generation ordering in write-side dedup."""

from pathlib import Path
import sys
from unittest import TestCase, TestLoader, TextTestRunner
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
ROOT = next(path for path in HERE.parents if (path / "tests/_env_guard.py").is_file())
sys.path[:0] = [str(ROOT / "tests"), str(ROOT)]
import _env_guard  # noqa: F401,E402 - isolate the engine path before importing fixtures
import _test_write_dedup_vector_reuse as accepted  # noqa: E402


class GenerationOrder(TestCase):
    def setUp(self):
        self.fixture = accepted.WriteDedupReuse()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()

    def test_cloud_local_only_veto_never_loads_the_candidate_cache(self):
        fixture, engine = self.fixture, accepted.engine
        target = fixture.seed_target()
        peer, row = fixture.peer("exact-cloud-alias")
        with patch.multiple(engine, EMBED_PROVIDER="openai", EMBED_MODEL=accepted.MODEL,
                            EMBED_BASE_URL=accepted.CLOUD_URL, LOCAL_ONLY_PROJECTS={accepted.PROJECT}):
            self.assertTrue(engine.save_embed_meta({"model": "openai:" + accepted.MODEL, "prefixed": False}))
            proof = accepted.input_proof(provider="openai", endpoint=accepted.CLOUD_URL)
            fixture.publish_cache({accepted.STEM: target | {"embedding_input_sha256": proof}, peer.stem: row})
            fixture.cold()
            self.assertTrue(engine.embed_cache_usable())
            self.assertTrue(engine.is_local_only(accepted.PROJECT))
            with (patch.object(engine, "load_embed_cache", wraps=engine.load_embed_cache) as cache_reads,
                  fixture.lease()):
                result = engine._near_duplicate_paths(fixture.folder, accepted.PROJECT, "decision", accepted.TITLE,
                                                      accepted.DESCRIPTION, accepted.PREVENTION, {accepted.STEM})
        self.assertEqual(result, [])
        self.assertEqual(fixture.requests, [])
        self.assertIsNone(engine._NDUP_LAST_VEC[0])
        self.assertEqual(engine._NDUP_MEMO, [None, None])
        cache_reads.assert_not_called()

    def test_fresh_transport_scores_the_generation_published_during_the_request(self):
        fixture, engine = self.fixture, accepted.engine
        target = fixture.seed_target()
        del target["embedding_input_sha256"]
        old_peer, old_row = fixture.peer("generation-a")
        fresh_peer, fresh_row = fixture.peer("generation-b")
        before = old_peer.read_bytes()
        fixture.publish_cache({accepted.STEM: target, old_peer.stem: old_row})
        generation_a = engine._embed_cache_sig()
        fixture.cold()
        requests = []

        def transport(url, payload, headers, timeout):
            requests.append(payload["input"])
            self.assertEqual(engine._embed_cache_sig(), generation_a)
            self.assertTrue(engine.save_embed_cache({accepted.STEM: target, fresh_peer.stem: fresh_row}))
            self.assertNotEqual(engine._embed_cache_sig(), generation_a)
            return {"embeddings": [accepted.PERSISTED]}

        with (patch.object(engine, "_embed_http", side_effect=transport),
              patch.object(engine, "_twin_retirement_lossless", wraps=engine._twin_retirement_lossless) as gate):
            self.assertEqual(fixture.write(), accepted.STEM)

        self.assertEqual(requests, [accepted.INPUT])
        self.assertEqual([call.args[0] for call in gate.call_args_list], [fresh_peer])
        self.assertEqual(old_peer.read_bytes(), before)
        self.assertFalse(fresh_peer.exists())
        self.assertTrue((fixture.folder / "Superseded" / fresh_peer.name).is_file())

    def test_reuse_scores_the_admitted_snapshot_even_with_a_same_stamp_stale_memo(self):
        fixture, engine = self.fixture, accepted.engine
        target = fixture.seed_target()
        old_peer, old_row = fixture.peer("stale-alias")
        fresh_peer, fresh_row = fixture.peer("current-alias")
        before = old_peer.read_bytes()
        fixture.publish_cache({accepted.STEM: target, old_peer.stem: old_row})
        stale = engine.load_embed_cache()
        current = {accepted.STEM: target, fresh_peer.stem: fresh_row}
        fixture.publish_cache(current)
        fresh_stamp = engine._embed_cache_sig()
        fixture.cold()
        self.assertEqual(set(stale), {accepted.STEM, old_peer.stem})
        self.assertEqual(set(engine.load_embed_cache()), {accepted.STEM, fresh_peer.stem})
        self.assertTrue(engine._cache_generation_safe())
        engine._NDUP_MEMO[:] = [fresh_stamp, stale]

        with patch.object(engine, "_twin_retirement_lossless", wraps=engine._twin_retirement_lossless) as gate:
            self.assertEqual(fixture.write(), accepted.STEM)

        self.assertEqual([call.args[0] for call in gate.call_args_list], [fresh_peer])
        self.assertEqual(old_peer.read_bytes(), before)
        self.assertFalse(fresh_peer.exists())
        self.assertTrue((fixture.folder / "Superseded" / fresh_peer.name).is_file())
        self.assertEqual(fixture.requests, [])


if __name__ == "__main__":
    sys.addaudithook(accepted.blocked_socket)
    result = TextTestRunner(verbosity=2).run(TestLoader().loadTestsFromTestCase(GenerationOrder))
    raise SystemExit(0 if result.testsRun == 3 and result.wasSuccessful() and not result.skipped else 1)
