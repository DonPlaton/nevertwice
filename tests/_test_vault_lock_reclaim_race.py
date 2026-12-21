"""A delayed stale-lock reclaimer must not evict a newly acquired live owner."""
import os
import queue
import subprocess
import sys
import threading
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import _env_guard  # noqa: F401,E402
from _sandbox import make_sandbox  # noqa: E402
from nevertwice import memory_hook as m  # noqa: E402

vault = make_sandbox(m, offline=True)
lock = vault / ".lock"
dead = 2147483647
assert not m._pid_alive(dead), "fixture PID must be dead"
lock.write_text(str(dead), encoding="ascii")
env = {k: v for k, v in os.environ.items() if not k.startswith(("NEVERTWICE_", "CLAUDE_MEMORY_", "ANAMNESIS_"))}
env.update(NEVERTWICE_VAULT=str(vault), NEVERTWICE_HOME=str(vault), NEVERTWICE_DOTENV="explicit",
           NEVERTWICE_ENV_FILE=str(vault / "absent.env"), NEVERTWICE_PROJECTS_ROOT=str(vault / "transcripts"))
program = """import sys
from nevertwice import memory_hook as m
assert sys.stdin.readline().strip() == 'GO'
assert m.acquire_lock(timeout_s=8)
print('OWNED', flush=True)
try:
    sys.stdin.readline()
finally:
    m.release_lock()
"""
child = subprocess.Popen([sys.executable, "-c", program], cwd=HERE.parent, env=env,
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         text=True, encoding="utf-8")
events = queue.Queue()
reader = threading.Thread(target=lambda: events.put(child.stdout.readline().strip()), daemon=True)
reader.start()
alive = m._pid_alive
entered = False
other_owned = False


def delayed_check(pid):
    global entered, other_owned
    if pid == dead and not entered:
        entered = True
        child.stdin.write("GO\n")
        child.stdin.flush()
        try:
            other_owned = events.get(timeout=0.6) == "OWNED"
        except queue.Empty:
            pass  # A serialized reclaimer correctly keeps the contender waiting.
        return False
    return alive(pid)


acquired = False
try:
    with patch.object(m, "_pid_alive", side_effect=delayed_check):
        acquired = m.acquire_lock(timeout_s=2)
    print({"reclaimer_acquired": acquired, "contender_already_owned": other_owned}, flush=True)
    assert not (acquired and other_owned), "stale reclaimer evicted a fresh live lock: two writers own it"
    if other_owned:
        assert lock.read_text().strip() == str(child.pid), "fresh holder's PID was replaced"
    if acquired:
        m.release_lock()
        acquired = False
    if not other_owned:
        assert events.get(timeout=8) == "OWNED"
    child.stdin.write("STOP\n")
    child.stdin.flush()
    output, errors = child.communicate(timeout=10)
    assert child.returncode == 0, errors + output
    assert not lock.exists()
finally:
    if acquired:
        m.release_lock()
    if child.poll() is None:
        child.kill()
        child.communicate(timeout=10)
print("Stale reclaim handoff: passed")
