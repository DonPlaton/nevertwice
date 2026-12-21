"""FileGate strict_io distinguishes kernel lock contention (GateBusy) from IO errors."""
from __future__ import annotations

import errno
import os
import subprocess
import sys
import time
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import _env_guard  # noqa: F401,E402
from _sandbox import make_sandbox  # noqa: E402
from nevertwice import memory_hook as m, store_state  # noqa: E402

passed = failed = 0


def check(label: str, condition: bool) -> None:
    global passed, failed
    print(("  ok   " if condition else "  FAIL ") + label)
    passed += int(bool(condition))
    failed += int(not condition)


check("GateBusy is exposed as an OSError subclass",
      hasattr(store_state, "GateBusy") and issubclass(store_state.GateBusy, OSError))

vault = make_sandbox(m, offline=True)
gate_path = vault / ".logs" / ".lock.guard"
gate_path.parent.mkdir(parents=True, exist_ok=True)

# 1. Default strict_io=False preserves existing behavior (raw OSError on contention)
program = """import sys
from pathlib import Path
from nevertwice.store_state import FileGate
with FileGate(Path(sys.argv[1]), timeout_s=5):
    print('OWNED', flush=True)
    sys.stdin.readline()
"""
child = subprocess.Popen([sys.executable, "-c", program, str(gate_path)], cwd=HERE.parent,
                         env=os.environ.copy(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, text=True, encoding="utf-8")
try:
    line = child.stdout.readline().strip()
    assert line == "OWNED", f"child handshake failed: got {line!r}, stderr={child.stderr.read()!r}"
    default_exc = None
    try:
        with store_state.FileGate(gate_path):
            pass
    except OSError as exc:
        default_exc = exc
    check("default strict_io=False raises OSError (not GateBusy) on contention",
          default_exc is not None and not isinstance(default_exc, getattr(store_state, "GateBusy", type("X", (), {}))))

    strict_exc = None
    try:
        with store_state.FileGate(gate_path, timeout_s=0.05, strict_io=True):
            pass
    except OSError as exc:
        strict_exc = exc
    check("strict_io=True raises GateBusy on real lock contention",
          hasattr(store_state, "GateBusy") and isinstance(strict_exc, store_state.GateBusy))
    child.kill()
    child.communicate(timeout=10)
finally:
    if child.poll() is None:
        child.kill()
        child.communicate(timeout=10)

# 2. Non-contention OSError under strict_io=True propagates immediately without waiting
platform = __import__("msvcrt" if os.name == "nt" else "fcntl")
operation = "locking" if os.name == "nt" else "lockf"
t0 = time.monotonic()
calls = 0


def fail_eio(*args, **kwargs):
    global calls
    calls += 1
    raise OSError(errno.EIO, "fixture io failure")


io_exc = None
with patch.object(platform, operation, side_effect=fail_eio):
    try:
        with store_state.FileGate(gate_path, timeout_s=2.0, strict_io=True):
            pass
    except OSError as exc:
        io_exc = exc
elapsed = time.monotonic() - t0
check("strict_io=True re-raises non-contention OSError immediately (1 attempt, not GateBusy)",
      io_exc is not None and io_exc.errno == errno.EIO and calls == 1
      and elapsed < 1.0 and not isinstance(io_exc, store_state.GateBusy))

# 3. acquire_lock(strict_io=True) propagates open error (e.g. .logs is a regular file) immediately
vault2 = make_sandbox(m, offline=True)
(vault2 / ".logs").write_text("blocker", encoding="utf-8")
t1 = time.monotonic()
lock_default = m.acquire_lock(timeout_s=0.05)
check("acquire_lock default strict_io=False returns False when .logs is blocked",
      lock_default is False)

lock_exc = None
t2 = time.monotonic()
try:
    m.acquire_lock(timeout_s=2.0, strict_io=True)
except OSError as exc:
    lock_exc = exc
check("acquire_lock(strict_io=True) raises OSError immediately when .logs is blocked",
      lock_exc is not None and (time.monotonic() - t2) < 1.0)

# 4. acquire_lock(strict_io=True) propagates FileGate open error immediately
vault3 = make_sandbox(m, offline=True)
(vault3 / ".logs").mkdir(parents=True, exist_ok=True)
t3 = time.monotonic()
guard_open_calls = 0
real_open = store_state.os.open


def fail_guard_open(path, *args, **kwargs):
    global guard_open_calls
    if str(path).endswith(".lock.guard"):
        guard_open_calls += 1
        raise PermissionError(errno.EACCES, "cannot open guard file")
    return real_open(path, *args, **kwargs)


guard_exc = None
with patch.object(store_state.os, "open", side_effect=fail_guard_open):
    try:
        m.acquire_lock(timeout_s=2.0, strict_io=True)
    except OSError as exc:
        guard_exc = exc
check("acquire_lock(strict_io=True) propagates guard open failure in 1 attempt",
      isinstance(guard_exc, PermissionError) and guard_open_calls == 1
      and (time.monotonic() - t3) < 1.0)

# 5. acquire_lock(strict_io=True) returns False (does not raise) on GateBusy contention
gate_path3 = vault3 / ".logs" / ".lock.guard"
child2 = subprocess.Popen([sys.executable, "-c", program, str(gate_path3)], cwd=HERE.parent,
                          env=os.environ.copy(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True, encoding="utf-8")
try:
    line2 = child2.stdout.readline().strip()
    assert line2 == "OWNED", f"child2 handshake failed: got {line2!r}, stderr={child2.stderr.read()!r}"
    t4 = time.monotonic()
    busy_ret = m.acquire_lock(timeout_s=0.08, strict_io=True)
    check("acquire_lock(strict_io=True) returns False on GateBusy contention",
          busy_ret is False and (time.monotonic() - t4) >= 0.05)
    child2.kill()
    child2.communicate(timeout=10)
finally:
    if child2.poll() is None:
        child2.kill()
        child2.communicate(timeout=10)

# 6. F2: Windows EDEADLOCK is treated as contention (GateBusy) and preserves winerror/filename
deadlock_errno = getattr(errno, "EDEADLOCK", 36)
win_exc = OSError(deadlock_errno, "resource deadlock", str(gate_path), 33)
caught_dl = None
with patch.object(store_state.os, "name", "nt"), \
        patch.dict(sys.modules, {"msvcrt": type("FakeMsvcrt", (), {
            "LK_NBLCK": 2, "LK_UNLCK": 0,
            "locking": staticmethod(lambda *a, **k: (_ for _ in ()).throw(win_exc)),
        })()}):
    try:
        with store_state.FileGate(gate_path, timeout_s=0.05, strict_io=True):
            pass
    except OSError as exc:
        caught_dl = exc
check("F2: Windows EDEADLOCK raises GateBusy preserving filename and winerror",
      isinstance(caught_dl, store_state.GateBusy)
      and caught_dl.filename == str(gate_path)
      and getattr(caught_dl, "winerror", None) == 33)

print(f"{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
