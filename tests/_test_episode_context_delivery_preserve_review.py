"""A neighboring topic switch cannot evict a separately query-supported source.

This is a development regression from the observed selection tradeoff, not an
unseen evaluation or a test that lexical matching proves semantic entailment.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import _env_guard  # noqa: F401, E402 - arm isolation before helper or product imports
from _test_episode_context_delivery import DAY, DeliveryFixture, quote_chars  # noqa: E402
from nevertwice import memory_hook as m  # noqa: E402


class ContextPreservationReview(DeliveryFixture):
    def test_topic_switch_neighbor_cannot_displace_an_independent_supported_statement(self):
        self.install(answer="Separately, the weather today was rainy.")
        tail = (f"[Date: {DAY} | Speaker: user] cedarworkshop539: I bought the cobalt permit. "
                + "I also checked the packing records. " * 8)
        path = self.vault / self.sources[self.tail]["episode_source"]
        previous = self.sources[self.tail]["desc"]
        path.write_bytes(path.read_bytes().replace(previous.encode("utf-8"), tail.encode("utf-8")))
        cache = m.load_embed_cache()
        cache[self.tail]["desc"] = tail
        m.save_embed_cache(cache)
        before = {p.name: p.read_bytes() for p in (self.vault / "Episodes").glob("*.md")}
        first = self.recall(k=1)[0]
        hits = self.recall()
        self.assertEqual(hits[0], first)
        self.assertEqual([hit["stem"] for hit in hits], [self.head, self.tail],
                         "a structurally adjacent topic switch displaced independently supported evidence")
        self.assertEqual(hits[1]["description"], tail)
        self.assertNotIn(self.answer, [hit["stem"] for hit in hits])
        self.assertLessEqual(quote_chars(hits), len(self.head_desc) + len(tail))
        self.assertEqual(before, {p.name: p.read_bytes() for p in (self.vault / "Episodes").glob("*.md")})


if __name__ == "__main__":
    result = unittest.main(verbosity=2, exit=False).result
    raise SystemExit(0 if result.testsRun > 0 and result.wasSuccessful() else 1)
