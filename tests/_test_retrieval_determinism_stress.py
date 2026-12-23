"""V2 Determinism Contract: 5-run stress test under concurrent CPU load.

Verifies that `memory_search.search_core` returns byte-identical ordered stems, scores,
`xrerank_score`, `earlier` metadata, and explicit `mode` markers (including `xrerank_fallback`
and `lexical (no embedder)`) across 5 repeated runs with shuffled embed-cache dict insertion
order while 4 background CPU burn threads contend for scheduling.

Hermetic and offline: zero network, zero GPU required.
"""
from __future__ import annotations

import hashlib
import json
import random
import sys
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(HERE), str(ROOT)]
import _env_guard  # noqa: F401,E402
from _sandbox import make_sandbox  # noqa: E402
from nevertwice import api, memory_hook as m, memory_search as ms  # noqa: E402
ce = ms._ce


def _cpu_burn(stop_evt: threading.Event) -> None:
    buf = b"prism-v2-cpu-stress" * 256  # >2048 B so OpenSSL releases the GIL for true CPU contention
    while not stop_evt.is_set():
        buf = hashlib.sha256(buf).digest() * 150


def _shuffled_cache(base: dict, seed: int) -> dict:
    items = list(base.items())
    random.Random(seed).shuffle(items)
    return dict(items)


def _snapshot(results: list[dict], mode: str) -> str:
    return json.dumps(
        {
            "mode": mode,
            "items": [
                {
                    "stem": r.get("stem"),
                    "score": r.get("score"),
                    "xrerank_score": r.get("xrerank_score"),
                    "earlier": r.get("earlier"),
                    "low_confidence": r.get("low_confidence"),
                }
                for r in results
            ],
        },
        sort_keys=True,
        ensure_ascii=False,
    )


class RetrievalDeterminismStressTests(unittest.TestCase):
    def setUp(self):
        self.vault = make_sandbox(m, offline=True)
        # Build synthetic cache with deliberate exact score ties across 2 sessions + 2 standalone notes.
        vec_tie = [0.8, 0.2, 0.1, 0.0]
        self.cache = {}
        for idx, (stem, title, desc) in enumerate([
            ("episode-2026-10-01-s1-1", "Session 1 chunk 1", "alpha query timeout retry"),
            ("episode-2026-10-01-s1-2", "Session 1 chunk 2", "alpha query timeout retry"),
            ("episode-2026-10-01-s1-3", "Session 1 chunk 3", "alpha query timeout retry"),
            ("episode-2026-10-02-s2-1", "Session 2 chunk 1", "alpha query timeout retry"),
            ("episode-2026-10-02-s2-2", "Session 2 chunk 2", "alpha query timeout retry"),
            ("2026-10-03-p-mistake-zeta", "Zeta mistake", "alpha query timeout retry"),
            ("2026-10-03-p-mistake-beta", "Beta mistake", "alpha query timeout retry"),
            ("2026-10-03-p-mistake-alpha", "Alpha mistake", "alpha query timeout retry"),
        ]):
            if "episode" in stem:
                self.assertIsNotNone(ms._ep_sess_key(stem), f"bad episode stem: {stem}")
            self.cache[stem] = {
                "project": "p",
                "ntype": "episode" if "episode" in stem else "mistake",
                "title": title,
                "desc": desc,
                "prevention": "check timeout",
                "recurrence": 1,
                "vec": vec_tie,
            }
        self.qvec = list(vec_tie)

    def _run_five_under_load(self, fn):
        stop = threading.Event()
        threads = [threading.Thread(target=_cpu_burn, args=(stop,), daemon=True) for _ in range(4)]
        for t in threads:
            t.start()
        try:
            snaps = [fn(run_idx) for run_idx in range(5)]
        finally:
            stop.set()
            for t in threads:
                t.join(timeout=2)
        for i in range(1, 5):
            self.assertEqual(snaps[0], snaps[i], f"Non-deterministic output at run {i}: {snaps[i]} != {snaps[0]}")
        return snaps[0]

    def test_five_run_determinism_2x2_hybrid_and_fallbacks(self):
        # Deliberate near-ties in stub CE scores so D1 stem tie-break is exercised.
        def _fake_scores(_query, passages):
            return [1.2345671 if i % 2 == 0 else 1.2345671 for i in range(len(passages))]

        with patch.object(m, "embed_cache_usable", return_value=True), \
             patch.object(m, "embedder_available", return_value=True), \
             patch.object(m, "embed_text", return_value=self.qvec), \
             patch.object(ce, "rerank_scores", side_effect=_fake_scores):
            for xrerank in (False, True):
                for diversify in (False, True):
                    def _run_once(run_idx, _xr=xrerank, _dv=diversify):
                        with patch.object(m, "load_embed_cache", return_value=_shuffled_cache(self.cache, 100 + run_idx)):
                            res, mode = ms.search_core("alpha query timeout", project="p", k=5, xrerank=_xr, diversify=_dv)
                        return _snapshot(res, mode)
                    raw = self._run_five_under_load(_run_once)
                    parsed = json.loads(raw)
                    if xrerank:
                        self.assertIn("+ xrerank", parsed["mode"])
                    else:
                        self.assertNotIn("xrerank", parsed["mode"])
                    # Verify D1 stem tie-break when xrerank=True and diversify=False,
                    # and confirm both episode hits come from the same session (s1).
                    if xrerank and not diversify:
                        stems = [x["stem"] for x in parsed["items"]]
                        self.assertEqual(stems, sorted(stems))
                        ep_stems = [s for s in stems if s.startswith("episode-")]
                        self.assertEqual(len(ep_stems), 2, f"expected 2 episode hits, got {stems}")
                        self.assertIsNotNone(ms._ep_sess_key(ep_stems[0]))
                        self.assertEqual(ms._ep_sess_key(ep_stems[0]), ms._ep_sess_key(ep_stems[1]))
                    # Verify post-rerank diversify=True spreads episodes across distinct sessions (s1 vs s2).
                    if diversify:
                        head_eps = [x["stem"] for x in parsed["items"] if x["stem"].startswith("episode-")]
                        self.assertEqual(len(head_eps), 2, f"expected 2 episode hits, got {parsed['items']}")
                        self.assertIsNotNone(ms._ep_sess_key(head_eps[0]))
                        self.assertIsNotNone(ms._ep_sess_key(head_eps[1]))
                        self.assertNotEqual(ms._ep_sess_key(head_eps[0]), ms._ep_sess_key(head_eps[1]))

    def test_five_run_determinism_lexical_and_ce_fallback_markers(self):
        # 1. Explicit CE fallback marker when cross-encoder raises.
        before_fb = ms.SEARCH_STATS.get("xrerank_fallbacks", 0)
        with patch.object(m, "embed_cache_usable", return_value=True), \
             patch.object(m, "embedder_available", return_value=True), \
             patch.object(m, "embed_text", return_value=self.qvec), \
             patch.object(ce, "rerank_scores", side_effect=RuntimeError("boom")):
            def _run_ce_fb(run_idx):
                with patch.object(m, "load_embed_cache", return_value=_shuffled_cache(self.cache, 200 + run_idx)):
                    res, mode = ms.search_core("alpha query timeout", project="p", k=5, xrerank=True, diversify=False)
                return _snapshot(res, mode)
            raw = self._run_five_under_load(_run_ce_fb)
            self.assertIn("(xrerank_fallback)", json.loads(raw)["mode"])
            self.assertNotIn("+ xrerank", json.loads(raw)["mode"])
        self.assertEqual(ms.SEARCH_STATS["xrerank_fallbacks"] - before_fb, 5)

        # 2. Pure lexical fallback (embedder unavailable) stays deterministic across 5 runs.
        with patch.object(m, "embed_cache_usable", return_value=True), \
             patch.object(m, "embedder_available", return_value=False):
            def _run_lex(run_idx):
                with patch.object(m, "load_embed_cache", return_value=_shuffled_cache(self.cache, 300 + run_idx)):
                    res, mode = ms.search_core("alpha query timeout", project="p", k=5, xrerank=False, diversify=True)
                return _snapshot(res, mode)
            raw_lex = self._run_five_under_load(_run_lex)
            self.assertIn("lexical", json.loads(raw_lex)["mode"])

        # 3. api.recall forwards diversify only when explicitly provided (preserving _test_api contract).
        with patch.object(ms, "search_core", return_value=([], "hybrid")) as fake:
            api.recall("alpha", "p", 3, rerank=True)
            fake.assert_called_once_with("alpha", "p", 3, rerank=True, xrerank=None)
        with patch.object(ms, "search_core", return_value=([], "hybrid")) as fake:
            api.recall("alpha", "p", 3, xrerank=False, diversify=True)
            fake.assert_called_once_with("alpha", "p", 3, rerank=False, xrerank=False, diversify=True)

        # 4. V2 R2 default contract: auto enables diversify across budgets and reranker modes.
        with patch.dict(ms.os.environ, {"NEVERTWICE_SESSION_DIVERSIFY": "auto"}, clear=False):
            self.assertIs(ms._resolve_diversify(None, 10, False, True), True)
            self.assertIs(ms._resolve_diversify(None, 5, False, False), True)
            self.assertIs(ms._resolve_diversify(False, 5, False, False), False)
        with patch.dict(ms.os.environ, {"NEVERTWICE_SESSION_DIVERSIFY": "0"}, clear=False):
            self.assertIs(ms._resolve_diversify(None, 5, False, False), False)


if __name__ == "__main__":
    result = unittest.main(verbosity=2, exit=False).result
    raise SystemExit(0 if result.testsRun > 0 and result.wasSuccessful() else 1)
