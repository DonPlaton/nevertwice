"""Malformed provider output must not block a healthy same-process retry."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import _env_guard  # noqa: F401,E402
import _test_record_embedding_reuse as fixture  # noqa: E402
from nevertwice import memory_hook as m  # noqa: E402


class InvalidEmbeddingMemo(unittest.TestCase):
    def setUp(self):
        self.provider = fixture.RecordReuse()
        self.provider.setUp()
        self.addCleanup(self.provider.stack.close)

    def clear_observations(self):
        self.provider.requests.clear()
        self.provider.embedding.reset_mock()

    def test_malformed_response_does_not_block_a_healthy_retry_without_memo_reset(self):
        for ordinal, malformed in enumerate(([0.0, 0.0], [float("nan"), 0.0], ["invalid", 0.0])):
            with self.subTest(vector=malformed):
                record = (f"2026-10-30-reuse-pattern-memo-{ordinal}", *fixture.RECORD[1:4],
                          f"Independent same-process sample marker memo-{ordinal}.", *fixture.RECORD[5:])
                self.clear_observations()
                self.provider.vector = malformed
                m.update_embeddings([record])
                self.assertEqual(len(self.provider.requests), 1)
                self.clear_observations()
                self.provider.vector = [0.0, 1.0]
                # Keep the real dispatcher memo populated by the first response.
                m.update_embeddings([record])
                self.assertEqual(len(self.provider.requests), 1,
                                 "an invalid dispatcher memo suppressed the healthy retry")
                self.assertEqual(m.load_embed_cache()[record[0]]["vec"], [0.0, 1.0])

    def test_failed_response_does_not_block_a_healthy_retry_without_memo_reset(self):
        self.provider.respond = False
        m.update_embeddings([fixture.RECORD])
        self.assertEqual(len(self.provider.requests), 1)
        self.assertNotIn("vec", m.load_embed_cache()[fixture.STEM])
        self.clear_observations()
        self.provider.respond = True
        self.provider.vector = [0.0, 1.0]
        m.update_embeddings([fixture.RECORD])
        self.assertEqual(len(self.provider.requests), 1)
        self.assertEqual(m.load_embed_cache()[fixture.STEM]["vec"], [0.0, 1.0])


if __name__ == "__main__":
    result = unittest.main(verbosity=2, exit=False).result
    raise SystemExit(0 if result.testsRun > 0 and result.wasSuccessful() else 1)
