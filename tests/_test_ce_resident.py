#!/usr/bin/env python3
"""TDD tests for the resident cross-encoder worker lifecycle in nevertwice/reranker_ce.py.

Covers:
1. Zero import-time GPU/ML/network side effects and zero background threads at import.
2. Lazy resident reuse (loader invoked ONCE across N queries, config-change reload).
3. Explicit shutdown & restart, idempotent close(), idle timeout auto-unload, CUDA cache cleanup.
4. Thread-safety under concurrent calls (strict single-flight serialization, loader called once).
5. Bounded request timeout, tainted-worker recovery, error/mismatch/NaN fallback accounting
   (zero silent swallow), and memory_search.SEARCH_STATS["xrerank_fallbacks"] integration.
6. Optional CPU/GPU device selection (auto/cpu/cuda/invalid, fail-visible on missing CUDA).
7. Determinism (stem tie-break under near-ties, non-mutation of caller dicts).

Hermetic and offline: zero GPU, zero network, zero model downloads.
"""
from __future__ import annotations

import io
import math
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(HERE), str(ROOT)]

import _env_guard  # noqa: F401,E402
from _sandbox import make_sandbox  # noqa: E402
from nevertwice import memory_hook as m, memory_search as ms, reranker_ce as ce  # noqa: E402


class _FakeTensor:
    def __init__(self, vals):
        self._vals = list(vals)

    def to(self, _dev):
        return self

    def view(self, *_args):
        return self

    def float(self):
        return self

    def tolist(self):
        return list(self._vals)


class _FakeOutput:
    def __init__(self, vals):
        self.logits = _FakeTensor(vals)


class _FakeNoGrad:
    def __enter__(self):
        return None

    def __exit__(self, *_exc):
        return False


class _FakeCuda:
    def __init__(self, available: bool = False):
        self.available = available
        self.empty_cache_calls = 0

    def is_available(self):
        return self.available

    def empty_cache(self):
        self.empty_cache_calls += 1


class _FakeTorch:
    def __init__(self, cuda_available: bool = False):
        self.cuda = _FakeCuda(available=cuda_available)

    def no_grad(self):
        return _FakeNoGrad()


class _CompatFakeBatch(dict):
    def to(self, _dev):
        return self


class _CompatFakeTokenizer:
    def __call__(self, pairs, **_kw):
        return _CompatFakeBatch(pairs=pairs)


class _CompatFakeModel:
    def __init__(self, score_fn=None):
        self._score_fn = score_fn or (lambda q, p: float(len(set(q.lower().split()) & set(p.lower().split()))))

    def __call__(self, **inp):
        pairs = inp["pairs"]
        return _FakeOutput([self._score_fn(q, p) for q, p in pairs])


def _make_bundle(score_fn=None, dev="cpu", cuda_available=False):
    return {
        "tok": _CompatFakeTokenizer(),
        "model": _CompatFakeModel(score_fn=score_fn),
        "dev": dev,
        "torch": _FakeTorch(cuda_available=cuda_available),
    }


def _items(n: int = 4) -> list[dict]:
    return [
        {"stem": f"note-{i}", "title": f"title {i}", "description": f"alpha beta {'gamma' if i == 2 else ''}"}
        for i in range(n)
    ]


class ImportSideEffectsTests(unittest.TestCase):
    def test_import_has_no_heavy_ml_imports_or_threads(self):
        script = (
            "import sys, threading\n"
            f"sys.path.insert(0, {str(ROOT)!r})\n"
            "import nevertwice.reranker_ce as ce\n"
            "heavy = [m for m in ('torch', 'transformers', 'onnxruntime', 'sentence_transformers') if m in sys.modules]\n"
            "assert not heavy, f'heavy modules imported: {heavy}'\n"
            "assert threading.active_count() == 1, f'threads started at import: {threading.active_count()}'\n"
            "assert ce.enabled() in (True, False)\n"
            "assert ce.last_fallback() is False\n"
            "assert isinstance(ce.fallback_count(), int)\n"
            "st = ce.worker_stats()\n"
            "assert st['loaded'] is False\n"
            "assert ce.rerank_scores('q', []) == []\n"
            "assert ce.reorder('q', [{'stem': 'a'}], 1) == [{'stem': 'a'}]\n"
            "ce.close()\n"
            "heavy2 = [m for m in ('torch', 'transformers', 'onnxruntime', 'sentence_transformers') if m in sys.modules]\n"
            "assert not heavy2, f'heavy modules imported by empty calls: {heavy2}'\n"
            "assert threading.active_count() == 1, f'threads leaked: {threading.active_count()}'\n"
            "print('OK')\n"
        )
        proc = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, msg=f"stderr={proc.stderr}\nstdout={proc.stdout}")
        self.assertIn("OK", proc.stdout)


class ResidentRerankerTests(unittest.TestCase):
    def tearDown(self):
        ce.close()

    def test_lazy_resident_reuse_loads_once_across_n_queries(self):
        loads = 0
        calls = 0

        def fake_loader(model_name, device, max_len):
            nonlocal loads
            loads += 1
            return _make_bundle(dev="cpu")

        def fake_scorer(bundle, query, passages, batch_size, max_len):
            nonlocal calls
            calls += 1
            return [float(len(p)) + len(query) * 0.01 for p in passages]

        worker = ce.ResidentReranker(loader=fake_loader, scorer=fake_scorer, idle_timeout_s=0)
        try:
            self.assertFalse(worker.is_loaded())
            self.assertEqual(loads, 0)
            # Empty passages stay lazy.
            self.assertEqual(worker.score("hello", []), [])
            self.assertFalse(worker.is_loaded())
            self.assertEqual(loads, 0)

            for i in range(8):
                out = worker.score(f"query {i}", ["short", "a much longer passage"])
                self.assertEqual(len(out), 2)
                self.assertGreater(out[1], out[0])

            self.assertTrue(worker.is_loaded())
            self.assertEqual(loads, 1)
            self.assertEqual(calls, 8)
            st = worker.stats()
            self.assertEqual(st["loads"], 1)
            self.assertEqual(st["calls"], 8)
        finally:
            worker.close()

    def test_module_singleton_loads_once_and_reloads_on_config_change(self):
        loads = []
        bundle = _make_bundle(dev="cpu")

        def fake_load(model_name=None, device=None, max_len=None):
            loads.append((model_name, device, max_len))
            return bundle

        with patch.object(ce, "_load", side_effect=fake_load):
            ce.close()
            for i in range(5):
                scores = ce.rerank_scores("alpha", ["alpha beta", "unrelated"])
                self.assertEqual(len(scores), 2)
                self.assertGreater(scores[0], scores[1])
            self.assertEqual(len(loads), 1)

            # Changing MODEL must trigger reload rather than serving stale model.
            with patch.object(ce, "MODEL", "BAAI/other-reranker"):
                ce.rerank_scores("alpha", ["alpha beta", "unrelated"])
            self.assertEqual(len(loads), 2)
            self.assertEqual(loads[-1][0], "BAAI/other-reranker")

    def test_explicit_close_is_idempotent_cleans_cuda_and_restarts(self):
        loads = 0
        bundles = []

        def fake_loader(model_name, device, max_len):
            nonlocal loads
            loads += 1
            b = _make_bundle(dev="cuda", cuda_available=True)
            bundles.append(b)
            return b

        worker = ce.ResidentReranker(loader=fake_loader, idle_timeout_s=0)
        try:
            s1 = worker.score("alpha", ["alpha one", "beta two"])
            self.assertTrue(worker.is_loaded())
            self.assertEqual(loads, 1)

            worker.close()
            self.assertFalse(worker.is_loaded())
            self.assertEqual(bundles[0]["torch"].cuda.empty_cache_calls, 1)

            # Second close is a safe no-op.
            worker.close()
            self.assertEqual(bundles[0]["torch"].cuda.empty_cache_calls, 1)

            # Restart loads fresh and produces identical scores.
            s2 = worker.score("alpha", ["alpha one", "beta two"])
            self.assertEqual(s1, s2)
            self.assertEqual(loads, 2)
            self.assertTrue(worker.is_loaded())
            self.assertEqual(worker.stats()["closes"], 1)
        finally:
            worker.close()

    def test_idle_timeout_unloads_and_next_call_restarts(self):
        loads = 0

        def fake_loader(model_name, device, max_len):
            nonlocal loads
            loads += 1
            return _make_bundle(dev="cpu")

        worker = ce.ResidentReranker(loader=fake_loader, idle_timeout_s=0.12)
        try:
            worker.score("alpha", ["alpha beta", "gamma"])
            self.assertTrue(worker.is_loaded())
            self.assertEqual(loads, 1)

            deadline = time.monotonic() + 2.0
            while worker.is_loaded() and time.monotonic() < deadline:
                time.sleep(0.03)
            self.assertFalse(worker.is_loaded(), "worker did not auto-unload after idle_timeout_s")
            self.assertGreaterEqual(worker.stats()["idle_closes"], 1)

            worker.score("alpha", ["alpha beta", "gamma"])
            self.assertTrue(worker.is_loaded())
            self.assertEqual(loads, 2)
        finally:
            worker.close()

    def test_atexit_close_safely_unloads_default_worker(self):
        bundle = _make_bundle(dev="cpu")
        with patch.object(ce, "_load", return_value=bundle):
            ce.close()
            ce.rerank_scores("alpha", ["alpha", "beta"])
            self.assertTrue(ce.worker_stats()["loaded"])
            ce._atexit_close()
            self.assertFalse(ce.worker_stats()["loaded"])
            # Safe no-op when already closed.
            ce._atexit_close()
            self.assertFalse(ce.worker_stats()["loaded"])

    def test_thread_safety_single_flight_and_single_load(self):
        loads = 0
        in_flight = 0
        max_in_flight = 0
        guard = threading.Lock()
        errors: list[BaseException] = []
        outputs: list[list[float]] = []

        def fake_loader(model_name, device, max_len):
            nonlocal loads
            time.sleep(0.03)
            loads += 1
            return _make_bundle(dev="cpu")

        def fake_scorer(bundle, query, passages, batch_size, max_len):
            nonlocal in_flight, max_in_flight
            with guard:
                in_flight += 1
                max_in_flight = max(max_in_flight, in_flight)
            try:
                time.sleep(0.02)
                return [float(i + 1) for i in range(len(passages))]
            finally:
                with guard:
                    in_flight -= 1

        worker = ce.ResidentReranker(loader=fake_loader, scorer=fake_scorer, request_timeout_s=5.0, idle_timeout_s=0)
        barrier = threading.Barrier(10)

        def run_one():
            try:
                barrier.wait(timeout=5.0)
                res = worker.score("q", ["a", "b", "c"])
                with guard:
                    outputs.append(res)
            except BaseException as exc:  # noqa: BLE001
                with guard:
                    errors.append(exc)

        threads = [threading.Thread(target=run_one) for _ in range(10)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10.0)
        worker.close()

        self.assertEqual(errors, [])
        self.assertEqual(len(outputs), 10)
        self.assertTrue(all(o == [1.0, 2.0, 3.0] for o in outputs))
        self.assertEqual(loads, 1)
        self.assertEqual(max_in_flight, 1)

    def test_timeout_raises_counts_and_recovers_cleanly(self):
        slow = True
        release_evt = threading.Event()
        loads = 0

        def fake_loader(model_name, device, max_len):
            nonlocal loads
            loads += 1
            return _make_bundle(dev="cpu")

        def fake_scorer(bundle, query, passages, batch_size, max_len):
            if slow:
                release_evt.wait(timeout=2.0)
            return [2.0 for _ in passages]

        worker = ce.ResidentReranker(loader=fake_loader, scorer=fake_scorer, request_timeout_s=0.1, idle_timeout_s=0)
        try:
            t0 = time.monotonic()
            with self.assertRaises(TimeoutError):
                worker.score("q", ["a", "b"])
            elapsed = time.monotonic() - t0
            self.assertLess(elapsed, 1.0)
            self.assertEqual(worker.stats()["timeouts"], 1)

            # Next call must recover cleanly on a fresh executor rather than hanging behind the stuck call.
            slow = False
            res = worker.score("q", ["a", "b"])
            self.assertEqual(res, [2.0, 2.0])
            self.assertEqual(loads, 2)
        finally:
            release_evt.set()
            worker.close()

    def test_fallback_accounting_error_mismatch_nan_and_no_silent_swallow(self):
        items = _items(3)
        start_fb = ce.fallback_count()

        # 1. Runtime error
        err_buf = io.StringIO()
        with patch.object(ce, "rerank_scores", side_effect=TimeoutError("worker timed out")), \
             patch.object(ce.sys, "stderr", err_buf):
            out = ce.reorder("alpha", items, 2)
        self.assertEqual([r["stem"] for r in out], [items[0]["stem"], items[1]["stem"]])
        self.assertTrue(ce.last_fallback())
        self.assertIn("TimeoutError", ce.last_error() or "")
        self.assertIn("TimeoutError", err_buf.getvalue())
        self.assertEqual(ce.fallback_count() - start_fb, 1)

        # 2. Score length mismatch
        err_buf = io.StringIO()
        with patch.object(ce, "rerank_scores", return_value=[1.0]), \
             patch.object(ce.sys, "stderr", err_buf):
            out = ce.reorder("alpha", items, 3)
        self.assertEqual([r["stem"] for r in out], [r["stem"] for r in items])
        self.assertTrue(ce.last_fallback())
        self.assertIn("mismatch", (ce.last_error() or "").lower())
        self.assertTrue(err_buf.getvalue().strip())
        self.assertEqual(ce.fallback_count() - start_fb, 2)

        # 3. Non-finite (NaN) score must degrade rather than corrupt sort order
        err_buf = io.StringIO()
        with patch.object(ce, "rerank_scores", return_value=[1.0, math.nan, 0.5]), \
             patch.object(ce.sys, "stderr", err_buf):
            out = ce.reorder("alpha", items, 3)
        self.assertEqual([r["stem"] for r in out], [r["stem"] for r in items])
        self.assertTrue(ce.last_fallback())
        self.assertIn("finite", (ce.last_error() or "").lower())
        self.assertTrue(err_buf.getvalue().strip())
        self.assertEqual(ce.fallback_count() - start_fb, 3)

        # 4. Subsequent healthy call clears last_fallback / last_error while keeping cumulative count
        with patch.object(ce, "rerank_scores", return_value=[0.1, 0.9, 0.5]):
            out = ce.reorder("alpha", items, 2)
        self.assertEqual([r["stem"] for r in out], ["note-1", "note-2"])
        self.assertFalse(ce.last_fallback())
        self.assertIsNone(ce.last_error())
        self.assertEqual(ce.fallback_count() - start_fb, 3)

    def test_memory_search_xrerank_fallbacks_counter_on_timeout(self):
        make_sandbox(m, offline=True)
        cache = {
            f"note-{i}": {
                "project": "p",
                "ntype": "mistake",
                "title": f"title {i}",
                "desc": "alpha query timeout",
                "prevention": "check",
                "recurrence": 1,
                "vec": [1.0, 0.0, 0.0],
            }
            for i in range(4)
        }
        before = ms.SEARCH_STATS["xrerank_fallbacks"]
        with patch.object(m, "embed_cache_usable", return_value=True), \
             patch.object(m, "embedder_available", return_value=True), \
             patch.object(m, "embed_text", return_value=[1.0, 0.0, 0.0]), \
             patch.object(m, "load_embed_cache", return_value=cache), \
             patch.object(ce, "rerank_scores", side_effect=TimeoutError("deadline exceeded")), \
             patch.object(ce.sys, "stderr", io.StringIO()):
            res, mode = ms.search_core("alpha query timeout", project="p", k=3, xrerank=True, diversify=False)
        self.assertEqual(len(res), 3)
        self.assertIn("(xrerank_fallback)", mode)
        self.assertEqual(ms.SEARCH_STATS["xrerank_fallbacks"] - before, 1)

    def test_device_selection_cpu_cuda_auto_and_invalid(self):
        self.assertEqual(ce._resolve_device("cpu", cuda_available=True), "cpu")
        self.assertEqual(ce._resolve_device("auto", cuda_available=True), "cuda")
        self.assertEqual(ce._resolve_device("auto", cuda_available=False), "cpu")
        self.assertEqual(ce._resolve_device("cuda", cuda_available=True), "cuda")
        self.assertEqual(ce._resolve_device("cuda:0", cuda_available=True), "cuda:0")
        with self.assertRaises(RuntimeError):
            ce._resolve_device("cuda", cuda_available=False)
        with self.assertRaises(ValueError):
            ce._resolve_device("tpu", cuda_available=False)
        with patch.dict(ce.os.environ, {"NEVERTWICE_XRERANK_DEVICE": "cpu"}, clear=False):
            self.assertEqual(ce._resolve_device(None, cuda_available=True), "cpu")

    def test_reorder_determinism_and_no_input_mutation(self):
        items = [
            {"stem": "stem-c", "title": "c", "description": "x"},
            {"stem": "stem-a", "title": "a", "description": "x"},
            {"stem": "stem-b", "title": "b", "description": "x"},
        ]
        # Near-ties identical after round(..., 6) -> deterministic stem tie-break
        with patch.object(ce, "rerank_scores", return_value=[1.2345671, 1.2345672, 1.2345671]):
            out1 = ce.reorder("q", items, 3)
        rev = list(reversed(items))
        with patch.object(ce, "rerank_scores", return_value=[1.2345671, 1.2345672, 1.2345671]):
            out2 = ce.reorder("q", rev, 3)
        self.assertEqual([r["stem"] for r in out1], ["stem-a", "stem-b", "stem-c"])
        self.assertEqual([r["stem"] for r in out2], ["stem-a", "stem-b", "stem-c"])
        self.assertTrue(all("xrerank_score" not in r for r in items))

    def test_reorder_two_arg_mock_compatibility(self):
        items = _items(3)

        def two_arg_only(q, passages):
            return [0.2, 0.9, 0.4]

        with patch.object(ce, "rerank_scores", side_effect=two_arg_only):
            out = ce.reorder("alpha", items, 2)
        self.assertEqual([r["stem"] for r in out], ["note-1", "note-2"])

    def test_module_identity_matches_memory_search(self):
        self.assertIs(ms._ce, ce)
        self.assertIs(ms._ce._default_worker, ce._default_worker)

    def test_lock_contention_timeout_does_not_block(self):
        started = threading.Event()
        release = threading.Event()

        def fake_loader(model_name, device, max_len):
            return _make_bundle(dev="cpu")

        def slow_scorer(bundle, query, passages, batch_size, max_len):
            started.set()
            release.wait(timeout=2.0)
            return [1.0 for _ in passages]

        worker = ce.ResidentReranker(loader=fake_loader, scorer=slow_scorer, request_timeout_s=1.5, idle_timeout_s=0)
        holder_err: list[BaseException] = []

        def holder():
            try:
                worker.score("q", ["a", "b"], timeout_s=1.5)
            except BaseException as exc:  # noqa: BLE001
                holder_err.append(exc)

        t = threading.Thread(target=holder)
        t.start()
        try:
            self.assertTrue(started.wait(timeout=2.0))
            t0 = time.monotonic()
            with self.assertRaises(TimeoutError):
                worker.score("q", ["a", "b"], timeout_s=0.1)
            elapsed = time.monotonic() - t0
            self.assertLess(elapsed, 0.35, f"lock-wait timeout blocked for {elapsed:.3f}s")
            self.assertEqual(worker.stats()["timeouts"], 1)
        finally:
            release.set()
            t.join(timeout=3.0)
            worker.close()
        self.assertEqual(holder_err, [])

    def test_post_timeout_late_load_does_not_resurrect_global_state(self):
        load_release = threading.Event()
        load_finished = threading.Event()

        def slow_load_standalone(model_name=None, device=None, max_len=None):
            load_release.wait(timeout=2.0)
            try:
                return _make_bundle(dev="cpu")
            finally:
                load_finished.set()

        with patch.object(ce, "_load_standalone", side_effect=slow_load_standalone):
            ce.close()
            with self.assertRaises(TimeoutError):
                ce.rerank_scores("q", ["a", "b"], timeout_s=0.08)
            load_release.set()
            self.assertTrue(load_finished.wait(timeout=2.0))
            time.sleep(0.05)
            self.assertFalse(ce.worker_stats()["loaded"])
            self.assertNotIn("model", ce._state)
            self.assertNotIn("tok", ce._state)

    def test_load_succeeds_then_scorer_raises_clears_state(self):
        unloads = 0

        def fake_loader(model_name, device, max_len):
            return _make_bundle(dev="cpu")

        def failing_scorer(bundle, query, passages, batch_size, max_len):
            raise RuntimeError("scorer boom")

        def on_unload():
            nonlocal unloads
            unloads += 1

        worker = ce.ResidentReranker(loader=fake_loader, scorer=failing_scorer, on_unload=on_unload, idle_timeout_s=0)
        try:
            with self.assertRaises(RuntimeError):
                worker.score("q", ["a", "b"])
            self.assertFalse(worker.is_loaded())
            self.assertEqual(worker.stats()["loads"], 0)
            self.assertEqual(worker.stats()["errors"], 1)
            self.assertEqual(unloads, 1)
        finally:
            worker.close()

    def test_concurrent_fallback_isolation_and_exact_counter(self):
        items = _items(3)
        start_fb = ce.fallback_count()
        fail_threads = 10
        ok_threads = 10
        barrier = threading.Barrier(fail_threads + ok_threads)
        results: list[tuple[bool, bool, str | None]] = []
        guard = threading.Lock()

        def fake_scores(query, passages):
            if query.startswith("FAIL:"):
                raise RuntimeError(f"boom-{query}")
            time.sleep(0.01)
            return [0.1, 0.9, 0.3]

        def run_one(should_fail: bool, idx: int):
            q = f"{'FAIL' if should_fail else 'OK'}:{idx}"
            barrier.wait(timeout=5.0)
            ce.reorder(q, items, 2)
            # Yield briefly so competing threads run reorder() before we inspect thread-local state.
            time.sleep(0.02)
            with guard:
                results.append((should_fail, ce.last_fallback(), ce.last_error()))

        threads = [
            threading.Thread(target=run_one, args=(i < fail_threads, i))
            for i in range(fail_threads + ok_threads)
        ]
        with patch.object(ce, "rerank_scores", side_effect=fake_scores), \
             patch.object(ce.sys, "stderr", io.StringIO()):
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=10.0)

        self.assertEqual(len(results), fail_threads + ok_threads)
        self.assertEqual(ce.fallback_count() - start_fb, fail_threads)
        for should_fail, got_fb, got_err in results:
            if should_fail:
                self.assertTrue(got_fb)
                self.assertIn("RuntimeError", got_err or "")
            else:
                self.assertFalse(got_fb)
                self.assertIsNone(got_err)


if __name__ == "__main__":
    _res = unittest.main(verbosity=2, exit=False)
    sys.exit(0 if _res.result.wasSuccessful() else 1)
