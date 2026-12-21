"""Q13: readers preserve acknowledged writes and cannot move cache journals.

Replay races use real files and a cooperating writer in a separate process.
Read observers schedule writes after the actual file handle has closed.
"""
from __future__ import annotations

import argparse
import builtins
from contextlib import contextmanager
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(HERE), str(ROOT)]
import _env_guard  # noqa: F401,E402 - before engine execution
import sandbox_guard  # noqa: E402


def deny_network(event, args):
    if event in {"socket.connect", "socket.getaddrinfo"}:
        raise AssertionError("Cache acceptance attempted network access")


sys.addaudithook(deny_network)
from nevertwice import memory_hook as M  # noqa: E402

PREFIX = "nw-q13-cache-"
PRIMARY = "2025-01-02-cache-pattern-primary"
PREVIOUS = "2025-01-02-cache-pattern-previous"
REPLACEMENT = "2025-01-03-cache-pattern-replacement"


def record(title):
    return dict(ntype="pattern", project="cache", title=title, desc=title, prevention="", recurrence=1)


BASE = {PRIMARY: record("Original primary")}
OLD = {**BASE, PREVIOUS: record("Original journal entry")}
NEW_BASE = {REPLACEMENT: record("Replacement primary")}


def addition(number):
    return {f"2025-01-04-cache-pattern-add-{number}": record(f"New append {number}")}


def bind_vault(m, vault):
    if (vault.parent != Path(tempfile.gettempdir()).resolve() or not vault.name.startswith(PREFIX)
            or vault.resolve() != vault or not (vault / "transcripts").is_dir()):
        raise ValueError("Expected an owned test vault")
    m.PROJECTS_ROOT = vault / "transcripts"
    m._rebase_vault(vault)
    sandbox_guard.verify_no_live_paths()


def worker(m, action, vault, number):
    bind_vault(m, vault)
    if action == "observe":
        return dict(status="observed", view=m.load_embed_cache())
    if not m.acquire_lock(timeout_s=0.5):
        return dict(status="lease-busy")
    try:
        prior = m.load_embed_cache()
        if action == "fold":
            if prior != OLD or not m.save_embed_cache(dict(NEW_BASE)) or m._journal_path().exists():
                raise ValueError("The writer did not replace and fold the intended old pair")
            prior = NEW_BASE
        new = addition(number)
        if not m.save_embed_cache({**prior, **new}, put=new):
            raise ValueError("The writer did not acknowledge append")
    finally:
        m.release_lock()
    m._forget_memo()
    return dict(status="acknowledged", view=m.load_embed_cache())


@contextmanager
def after_file_read(path, callback):
    """Observe real whole-file reads after the OS handle is closed."""
    path_open, builtin_open = Path.open, builtins.open

    class Observe:
        def __init__(self, stream):
            self.stream, self.value = stream, None

        def __enter__(self):
            self.stream.__enter__()
            return self

        def __getattr__(self, name):
            return getattr(self.stream, name)

        def read(self, size=-1):
            value = self.stream.read(size)
            if size == -1:
                self.value = value
            return value

        def __exit__(self, typ, value, traceback):
            result = self.stream.__exit__(typ, value, traceback)
            if typ is None and self.value is not None:
                callback(self.value)
            return result

    def wrapped(opener):
        def open_file(name, *args, **kwargs):
            result = opener(name, *args, **kwargs)
            mode = args[0] if args else kwargs.get("mode", "r")
            if isinstance(name, (str, Path)) and Path(name) == path and mode in {"r", "rb", "rt"}:
                return Observe(result)
            return result
        return open_file

    with patch.object(Path, "open", wrapped(path_open)), patch.object(builtins, "open", wrapped(builtin_open)):
        yield


class CacheContract(unittest.TestCase):
    def seed(self, *, populated=True):
        self.vault = Path(tempfile.mkdtemp(prefix=PREFIX)).resolve()
        sandbox_guard.remove_at_exit(self.vault)
        (self.vault / "transcripts").mkdir()
        bind_vault(M, self.vault)
        self.primary, self.journal = M.EMBED_CACHE, M._journal_path()
        if populated:
            self.assertTrue(M.acquire_lock(timeout_s=4))
            try:
                self.assertTrue(M.save_embed_cache(dict(BASE)))
                self.assertTrue(M.save_embed_cache(dict(OLD), put={PREVIOUS: OLD[PREVIOUS]}))
            finally:
                M.release_lock()
        M._forget_memo()

    def child(self, action, number=1):
        cmd = [sys.executable, "-X", "utf8", "-B", str(Path(__file__).resolve())]
        cmd += ["--worker", action, str(self.vault), str(number)]
        result = subprocess.run(cmd, cwd=ROOT, capture_output=True, encoding="utf-8", timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def overlap(self, action, target):
        self.seed()
        path = self.primary if target == "primary" else self.journal
        expected_bytes = path.read_bytes()
        new = {**(NEW_BASE if action == "fold" else OLD), **addition(1)}
        observed, acknowledged_journal = [], []

        def publish_while_old_read_is_held(value):
            if observed:
                return
            raw = value.encode("utf-8") if isinstance(value, str) else value
            self.assertEqual(raw, expected_bytes)
            receipt = self.child(action)
            observed.append(receipt["status"])
            if receipt["status"] == "acknowledged":
                self.assertEqual(receipt["view"], new)
                acknowledged_journal.append(self.journal.read_bytes())
            else:
                self.assertEqual(receipt, dict(status="lease-busy"))

        with after_file_read(path, publish_while_old_read_is_held):
            overlap = M.load_embed_cache()
        self.assertEqual(len(observed), 1, "An actual old file read must reach the scheduling cut")
        if observed[0] == "lease-busy":
            self.assertEqual(self.child(action), dict(status="acknowledged", view=new))
            acknowledged_journal.append(self.journal.read_bytes())
        same_process = [M.load_embed_cache(), M.load_embed_cache()]
        independent = self.child("observe")["view"]
        journal_bytes = self.journal.read_bytes() if self.journal.exists() else None
        witness = dict(action=action, cut=target, writer=observed[0], overlap=sorted(overlap),
                       later=[sorted(x) for x in same_process], independent=sorted(independent),
                       journal_intact=journal_bytes == acknowledged_journal[0],
                       journal_set_aside=bool(list(self.vault.glob(self.journal.name + ".stale-*"))))
        print(json.dumps(witness), flush=True)
        self.assertEqual((overlap in (OLD, new), same_process, independent, journal_bytes,
                          witness["journal_set_aside"]), (True, [new, new], new, acknowledged_journal[0], False))

    def test_acknowledged_append_visible_after_old_journal_overlap(self):
        self.overlap("append", "journal")

    def test_fold_and_append_cannot_mix_with_old_primary(self):
        self.overlap("fold", "primary")

    def test_fold_and_append_cannot_quarantine_new_journal_after_old_read(self):
        self.overlap("fold", "journal")

    def test_exhaustion_after_three_drifts_is_explicit_and_next_read_recovers(self):
        self.seed()
        receipts, expected = [], dict(OLD)

        def drift_after_capture(_):
            number = len(receipts) + 1
            self.assertLessEqual(number, 3, "Reader exceeded its allowed capture attempts")
            expected.update(addition(number))
            receipt = self.child("append", number)
            self.assertEqual(receipt, dict(status="acknowledged", view=expected))
            receipts.append(receipt)

        value, error = None, None
        with after_file_read(self.journal, drift_after_capture):
            try:
                value = M.load_embed_cache()
            except RuntimeError as exc:
                error = exc
        print(json.dumps(dict(churn_appends=len(receipts), error=type(error).__name__,
                              returned_stems=sorted(value) if value is not None else None)), flush=True)
        self.assertIsNone(value, "A drifting read must not supply an apparent usable dict")
        self.assertIs(type(error), getattr(M, "CacheReadUnavailable", None))
        self.assertEqual(len(receipts), 3)
        self.assertFalse(list(self.vault.glob(self.journal.name + ".stale-*")))
        self.assertEqual(M.load_embed_cache(), expected)
        self.assertEqual(self.child("observe")["view"], expected)

    def test_warm_read_does_not_open_or_parse_cache_files(self):
        self.seed()
        cache = M.load_embed_cache()
        paths = {self.primary, self.journal, self.primary.with_suffix(".json.bak")}
        stats = []
        real_stat = os.stat

        def counted_stat(path, *args, **kwargs):
            if not isinstance(path, int) and Path(path) in paths:
                stats.append(Path(path))
            return real_stat(path, *args, **kwargs)

        def block_open(opener):
            def open_file(path, *args, **kwargs):
                if not isinstance(path, int) and Path(path) in paths:
                    self.fail("Warm hit opened a cache file")
                return opener(path, *args, **kwargs)
            return open_file

        with patch.object(Path, "open", block_open(Path.open)), \
                patch.object(builtins, "open", block_open(builtins.open)), \
                patch.object(os, "stat", counted_stat), \
                patch.object(json, "loads", side_effect=AssertionError("Warm hit parsed JSON")), \
                patch.object(M._store_state, "FileGate", side_effect=AssertionError("Warm hit opened a gate")):
            self.assertIs(M.load_embed_cache(), cache)
        self.assertLessEqual(len(stats), 4, "Warm hit exceeded two primary/journal stamp observations")
        self.assertEqual(cache, OLD)

    def test_warm_publication_does_not_return_none_across_reset(self):
        self.seed()
        self.assertEqual(M.load_embed_cache(), OLD)

        class ResetOnBorrow(dict):
            fired = False

            def observed(self, key, value):
                if key == "data" and value is not None and not self.fired:
                    self.fired = True
                    self.update(sig=None, data=None)
                return value

            def __getitem__(self, key):
                return self.observed(key, super().__getitem__(key))

            def get(self, key, default=None):
                return self.observed(key, super().get(key, default))

            def copy(self):
                result = super().copy()
                self.observed("data", result["data"])
                return result

        memo = ResetOnBorrow(M._EMBED_CACHE_MEMO)
        with patch.object(M, "_EMBED_CACHE_MEMO", memo):
            try:
                actual = M.load_embed_cache()
            except RuntimeError as exc:
                self.assertIs(type(exc), getattr(M, "CacheReadUnavailable", None))
            else:
                self.assertEqual(actual, OLD, "A reset cannot turn a positive cache lookup into None or a wrong view")
        self.assertTrue(memo.fired, "The reset must interleave with an observed warm borrow")
        self.assertEqual(M.load_embed_cache(), OLD)

    def unusable_journal(self, kind):
        self.seed()
        if kind == "malformed":
            self.journal.write_bytes(b"broken-header\n")
            return BASE
        self.primary.with_suffix(".json.bak").write_text(json.dumps(NEW_BASE), encoding="utf-8")
        self.primary.write_bytes(b"{broken primary")
        return NEW_BASE

    def test_stable_recovery_never_moves_journal_from_active_path(self):
        for kind in ("malformed", "backup"):
            with self.subTest(kind=kind):
                expected = self.unusable_journal(kind)
                journal = self.journal.read_bytes()
                self.assertEqual(M.load_embed_cache(), expected)
                self.assertIn("journal", M.LOG_FILE.read_text(encoding="utf-8").lower())
                self.assertTrue(self.journal.is_file(), "Load recovery must be read-only for journal files")
                self.assertEqual(self.journal.read_bytes(), journal)
                self.assertFalse(list(self.vault.glob(self.journal.name + ".stale-*")))

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker", nargs=3, metavar=("ACTION", "VAULT", "NUMBER"))
    args = parser.parse_args()
    if args.worker:
        action, vault, number = args.worker
        if action not in {"append", "fold", "observe"}:
            raise ValueError("Unknown fixture action")
        print(json.dumps(worker(M, action, Path(vault), int(number))))
    else:
        result = unittest.main(argv=[sys.argv[0]], verbosity=2, exit=False).result
        sys.exit(0 if result.wasSuccessful() and result.testsRun == 7 and not result.skipped else 1)
