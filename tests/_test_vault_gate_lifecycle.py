"""B9 gate: crash release, failed-enter cleanup and real fork descriptor safety."""
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import _env_guard  # noqa: F401,E402
from _sandbox import make_sandbox  # noqa: E402
from nevertwice import memory_hook as m, store_state  # noqa: E402

vault = make_sandbox(m, offline=True)
assert callable(getattr(store_state, "FileGate", None)), "new coordination gate is unavailable"
gate_path = vault / ".lock.guard"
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
    assert child.stdout.readline().strip() == "OWNED"
    refused = False
    try:
        with store_state.FileGate(gate_path):
            pass
    except OSError:
        refused = True
    assert refused, "live gate holder did not exclude another process"
    child.kill()
    child.communicate(timeout=10)
finally:
    if child.poll() is None:
        child.kill()
        child.communicate(timeout=10)
with store_state.FileGate(gate_path, timeout_s=1):
    pass
assert gate_path.exists(), "a persistent gate file must survive its holder's exit"

# A failing kernel lock must close its freshly opened descriptor.
platform = __import__("msvcrt" if os.name == "nt" else "fcntl")
operation = "locking" if os.name == "nt" else "lockf"
opened = []
actual_open = os.open


def remember_open(*args, **kwargs):
    fd = actual_open(*args, **kwargs)
    opened.append(fd)
    return fd


failed_enter = False
with patch.object(store_state.os, "open", side_effect=remember_open), \
        patch.object(platform, operation, side_effect=OSError("fixture lock failure")):
    try:
        with store_state.FileGate(gate_path):
            raise AssertionError("failed enter reached the protected body")
    except OSError:
        failed_enter = True
assert failed_enter and len(opened) == 1
closed = False
try:
    os.fstat(opened[0])
except OSError:
    closed = True
assert closed, "failed gate entry leaked a descriptor"

try:
    with store_state.FileGate(gate_path):
        raise RuntimeError("fixture protected-body failure")
except RuntimeError:
    pass
with store_state.FileGate(gate_path):
    pass

if hasattr(os, "fork"):
    import select
    import signal
    with store_state.FileGate(gate_path) as inherited:
        read_fd, write_fd = os.pipe()
        pid = os.fork()
        if pid == 0:
            os.close(read_fd)
            try:
                refused = False
                try:
                    with store_state.FileGate(gate_path):
                        pass
                except OSError:
                    refused = True
                assert refused, "child inherited the parent's kernel ownership"
                marker = os.open(str(vault / "child-marker"), os.O_CREAT | os.O_WRONLY, 0o600)
                inherited.__exit__(None, None, None)
                os.fstat(marker)  # copied context must not close an unrelated reused fd
                os.close(marker)
                os.write(write_fd, b"OK")
            finally:
                os._exit(0)
        ready = False
        try:
            os.close(write_fd)
            ready = bool(select.select([read_fd], [], [], 5)[0])
            assert ready and os.read(read_fd, 8) == b"OK", "fork gate lifecycle failed"
        finally:
            if not ready:
                os.kill(pid, signal.SIGKILL)
            os.close(read_fd)
            os.waitpid(pid, 0)
    print("Actual POSIX gate/fork descriptor lifecycle passed")
print("B9 kernel gate: exclusion, crash release, failed-enter cleanup and body-error release passed")
