"""Embedding-space decisions must cover the generation owned by the writer lock.

The public entrypoint, metadata files and kernel lock are real. A controlled
lock-handoff peer publishes a foreign generation between the initial observation
and acquisition; the embedding worker is a recording boundary, never a provider.
"""
from __future__ import annotations

import contextlib
import io
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import _env_guard  # noqa: F401,E402 - isolate before importing product code
from _sandbox import make_sandbox  # noqa: E402
from nevertwice import embed_index  # noqa: E402

m = embed_index.m
_SPACE_USABLE = m.embed_cache_usable


class EmbedSpaceLockOrder(unittest.TestCase):
    def setUp(self):
        self.vault = make_sandbox(m, prefix="embed_space_lock_", offline=True)
        self.real_acquire, self.real_release = m.acquire_lock, m.release_lock
        self.addCleanup(self.real_release)
        m.save_embed_meta({"model": m.embed_signature(), "prefixed": False})
        self.assertTrue(_SPACE_USABLE(), "initial synthetic generation must match the configured model")
        self.held = False
        self.events = []
        self.workers = []

    def invoke(self, *, foreign_handoff=False, space_error=False, worker_error=False):
        def acquire(**kwargs):
            acquired = self.real_acquire(**kwargs)
            self.events.append(("acquire", acquired))
            if acquired:
                self.held = True
                if foreign_handoff:
                    # Equivalent observed state to a prior owner publishing its
                    # generation just before our successful lock acquisition.
                    m.save_embed_meta({"model": "foreign:" + m.embed_signature(), "prefixed": False})
                    self.assertFalse(_SPACE_USABLE())
            return acquired

        def release():
            self.events.append(("release", self.held))
            self.real_release()
            self.held = False

        def usable():
            self.events.append(("space_check", self.held))
            if space_error and self.held:
                raise RuntimeError("synthetic locked space-check failure")
            return _SPACE_USABLE()

        def worker(rebuild):
            self.workers.append((rebuild, self.held))
            if worker_error:
                raise RuntimeError("synthetic embedding-worker failure")

        with patch.object(sys, "argv", ["embed_index.py"]), \
                patch.object(m, "embedder_available", return_value=True), \
                patch.object(m, "embed_cache_usable", side_effect=usable), \
                patch.object(m, "acquire_lock", side_effect=acquire), \
                patch.object(m, "release_lock", side_effect=release), \
                patch.object(m, "embed_text", side_effect=AssertionError("provider work is forbidden")), \
                patch.object(embed_index, "_run_embed", side_effect=worker), \
                contextlib.redirect_stderr(io.StringIO()):
            embed_index.main()

    def test_foreign_generation_at_lock_handoff_forces_rebuild_under_lock(self):
        self.invoke(foreign_handoff=True)
        self.assertEqual(self.workers, [(True, True)],
                         "incremental reuse must not consume a newly foreign-space generation")
        self.assertIn(("space_check", True), self.events,
                      "the selected generation must be checked after acquiring the writer lock")
        self.assertEqual(self.events[-1], ("release", True))
        self.assertFalse(self.held)

    def test_same_model_incremental_behavior_and_lock_release_are_preserved(self):
        self.invoke()
        self.assertEqual(self.workers, [(False, True)])
        self.assertEqual(self.events[-1], ("release", True))
        self.assertFalse(self.held)

    def test_worker_error_propagates_and_releases_the_real_lock(self):
        with self.assertRaisesRegex(RuntimeError, "synthetic embedding-worker failure"):
            self.invoke(worker_error=True)
        self.assertEqual(self.workers, [(False, True)])
        self.assertEqual(self.events[-1], ("release", True))
        self.assertFalse(self.held)

    def test_locked_space_check_error_releases_without_running_the_worker(self):
        with self.assertRaisesRegex(RuntimeError, "synthetic locked space-check failure"):
            self.invoke(space_error=True)
        self.assertEqual(self.workers, [])
        self.assertEqual(self.events[-1], ("release", True))
        self.assertFalse(self.held)


if __name__ == "__main__":
    result = unittest.main(verbosity=2, exit=False).result
    raise SystemExit(0 if result.testsRun > 0 and result.wasSuccessful() else 1)
