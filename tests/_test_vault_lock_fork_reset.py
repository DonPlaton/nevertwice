"""A forked child must not inherit an unusable process-local ownership gate."""
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import _env_guard  # noqa: F401,E402
from _sandbox import make_sandbox  # noqa: E402
from nevertwice import memory_hook as m  # noqa: E402

make_sandbox(m, offline=True)
assert callable(getattr(m, "_vault_lock_after_fork", None)), "fork reset is missing"
previous = m._LOCK_THREAD_GATE
previous.acquire()
try:
    m._LOCK_THREAD_OWNERS[Path("fixture")] = (os.getpid(), 123)
    m._vault_lock_after_fork()
    assert m._LOCK_THREAD_GATE is not previous
    assert m._LOCK_THREAD_GATE.acquire(blocking=False), "child gate remains locked"
    m._LOCK_THREAD_GATE.release()
    assert m._LOCK_THREAD_OWNERS == {}, "child inherited parent ownership"
finally:
    previous.release()

if hasattr(os, "fork"):
    import select
    read_fd, write_fd = os.pipe()
    m._LOCK_THREAD_GATE.acquire()
    pid = os.fork()
    if pid == 0:
        os.close(read_fd)
        try:
            result = not m.holds_lock()
            os.write(write_fd, b"OK" if result else b"FAIL")
        finally:
            os._exit(0)
    try:
        os.close(write_fd)
        assert select.select([read_fd], [], [], 5)[0], "real fork child deadlocked"
        assert os.read(read_fd, 8) == b"OK"
    finally:
        m._LOCK_THREAD_GATE.release()
        os.close(read_fd)
        os.waitpid(pid, 0)
    print("Real POSIX fork gate reset: passed")
else:
    print("Portable reset lifecycle: passed; actual os.fork is unavailable on Windows")
